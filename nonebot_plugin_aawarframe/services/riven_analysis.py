# Desc: 合并紫卡 OCR 文字，按 split 与编辑距离匹配武器及词条并计算相对均值评级。
# Date: 2026-11-28
# Author: Aameow

import re
import unicodedata
from bisect import bisect_right

from rapidfuzz import fuzz, process

from ..grq import get_grq
from ..grq.normalizer import normalize_name
from ..localization.riven_attributes import attributes, match_attribute_fuzzy
from ..models.common import Card, RivenAnalysisEntry, Section
from ..models.errors import UserInputError
from .riven_values import CLASS_NAMES, RivenValuesService, numerical_value

NUMBER = re.compile(
    r"^\s*(?:[^\w\u4e00-\u9fff+\-−－﹣×xX]*|[^\s+\-−－﹣×xX]{1,2}\s*)?"
    r"(?P<sign>[+−－﹣-]|[×xX])\s*(?P<value>\d+(?:[.,，。]\d+)?)\s*(?P<unit>[%％]?)"
)
NOISE_LINE = re.compile(r"^(?:段位\s*\d*|\d+|MR\s*\d+|Mastery\s*\d+)$", re.IGNORECASE)
LEADING_CAPACITY = re.compile(r"^\d+\s+")
RIVEN_SUFFIX_ONLY = re.compile(r"^[A-Za-z]{3,}(?:-[A-Za-z]+)?$|^[A-Za-z]+-$")


def text_rows(rows):
    lines = []
    # 行框中心分组，使被锁图标或列间隙拆开的数字和描述重新合并。
    for item in sorted(rows, key=lambda r: sum(p[1] for p in r["box"]) / 4):
        box = item["box"]
        y = sum(p[1] for p in box) / 4
        height = max(p[1] for p in box) - min(p[1] for p in box)
        x = min(p[0] for p in box)
        group = next(
            (
                line
                for line in reversed(lines)
                if abs(line["y"] - y) < max(5, min(line["height"], height) * 0.45)
            ),
            None,
        )
        if group is None:
            group = {"y": y, "height": height, "parts": []}
            lines.append(group)
        group["parts"].append((x, unicodedata.normalize("NFKC", item["text"]), item["score"]))
    output = []
    for line in lines:
        ordered = sorted(line["parts"])
        # 单字符图标碎片（如锁图标或属性图标）单独成框时置信度可能偏低，避免拉低整行可信度。
        substantial = [p[2] for p in ordered if len(p[1].strip()) >= 2]
        confidence = min(substantial) if substantial else min(p[2] for p in ordered)
        output.append((" ".join(p[1] for p in ordered), confidence))
    return output


def parse_stats(lines):
    """拆分标题与词条数值/描述，使用编辑距离匹配词条并合并折行。"""
    header, records = [], []
    for raw_text, confidence in lines:
        text = raw_text.strip()
        if not text or NOISE_LINE.fullmatch(text):
            continue
        match = NUMBER.search(text)
        # 避免将折行尾部“（重击时 x2）”误识别为派系伤害倍率。
        if match and match["sign"] in {"×", "x", "X"}:
            tail = text[match.end() :].strip()
            if not tail or tail.startswith((")", "）")):
                match = None
        # 容量、段位、循环次数均无正负号，已在上方过滤或仅归入头部。
        if match:
            if confidence < 0.65:
                raise UserInputError("词条文字不够清晰，请裁剪紫卡区域后重发。")
            value_text = re.sub(r"[,，。]", ".", match["value"])
            value = float(value_text)
            if match["sign"] in {"-", "−", "－", "﹣"}:
                value = -value
            records.append(
                {
                    "value": value,
                    "factor": match["sign"] in {"×", "x", "X"},
                    "digits": len(value_text.split(".")[1]) if "." in value_text else 0,
                    "text": text[match.end() :].strip(),
                }
            )
            continue

        if not records:
            if confidence >= 0.65:
                header.append(text)
            continue

        # 续行无前缀数字：若与上一行匹配同一词条或拼接后编辑距离更优，则合并为同一个词条。
        prev = records[-1]
        prev_match = match_attribute_fuzzy(prev["text"], min_score=65.0)
        cur_match = match_attribute_fuzzy(text, min_score=65.0, allow_tail_fragments=True)
        merged_text = prev["text"] + text
        merged_match = match_attribute_fuzzy(merged_text, min_score=65.0)

        if prev_match and cur_match and prev_match[0]["id"] == cur_match[0]["id"]:
            prev["text"] = merged_text
        elif merged_match and (not prev_match or merged_match[1] >= prev_match[1]):
            prev["text"] = merged_text

    if not 2 <= len(records) <= 4:
        raise UserInputError("未识别到完整词条，请保留武器名称和全部词条后重发。")

    # 强制访问一次属性表确保资源存在，并用编辑距离为每个词条定型。
    attributes()
    for record in records:
        matched = match_attribute_fuzzy(record["text"], min_score=70.0)
        if matched is None:
            raise UserInputError("有词条未能识别，请换一张清晰图片。")
        record["attribute"] = matched[0]
        if record["factor"] and record["attribute"]["unit"] != "faction":
            raise UserInputError("词条数值格式不明确，请重新截图。")
    if len({r["attribute"]["id"] for r in records}) != len(records):
        raise UserInputError("有词条重复或未识别完整，请重新截图。")
    return header, records


def _split_weapon_candidates(header: list[str]) -> list[str]:
    """按空格与英文后缀切分武器头部，保留纯武器名称候选。"""
    cleaned_lines = []
    for line in header:
        item = LEADING_CAPACITY.sub("", line).strip()
        if item and not RIVEN_SUFFIX_ONLY.fullmatch(item):
            cleaned_lines.append(item)
    if not cleaned_lines:
        cleaned_lines = [LEADING_CAPACITY.sub("", line).strip() for line in header if line.strip()]

    candidates = []
    seen = set()

    def add(value: str):
        val = value.strip()
        if val and val not in seen:
            seen.add(val)
            candidates.append(val)

    for line in reversed(cleaned_lines):
        tokens = line.split()
        # 1) 按空格 split 去掉末尾紫卡英文词缀（如 "信条·枢密 Vexi-" -> "信条·枢密"）
        if len(tokens) >= 2:
            add(" ".join(tokens[:-1]))
        if len(tokens) >= 3:
            add(" ".join(tokens[:-2]))
        # 2) 中英无空格粘连时从汉字后的英文词缀起点截断（如 "托里德Acri-" -> "托里德"）
        if re.search(r"[\u4e00-\u9fff]", line):
            zh_prefix = re.split(r"(?<=[\u4e00-\u9fff])\s*[A-Za-z]", line)[0]
            add(zh_prefix)
            add(re.split(r"[A-Za-z]", line)[0])
        add(line)
    return candidates


def _weapon_kind(weapon) -> str | None:
    kind = weapon.metadata.get("weapon_type")
    if kind not in CLASS_NAMES:
        kind = weapon.metadata.get("rivenType")
    kind = {"kitgun": "pistol", "zaw": "melee"}.get(kind, kind)
    return kind if kind in CLASS_NAMES else None


def weapon_from_header(header, allowed_kinds: set[str] | None = None):
    """通过 split 去后缀 + 编辑距离从 Riven 域名库匹配最接近的武器。"""
    grq = get_grq()
    domain = grq.domains["Riven"]
    candidates = _split_weapon_candidates(header)
    if not candidates:
        raise UserInputError("无法确定武器名称，请保留武器名称并重新截图。")

    def kind_ok(resource_id: str) -> bool:
        if not allowed_kinds:
            return True
        kind = _weapon_kind(grq.get("Riven", resource_id))
        return kind is None or kind in allowed_kinds

    # 1) 精确标准化匹配（优先最长武器名）
    exact_matches: dict[str, int] = {}
    for cand in candidates:
        key = normalize_name(cand)
        if key in domain.names:
            for resource_id in domain.names[key]:
                if kind_ok(resource_id):
                    exact_matches[resource_id] = max(exact_matches.get(resource_id, 0), len(key))
    if len(exact_matches) == 1:
        return grq.get("Riven", next(iter(exact_matches)))
    if exact_matches:
        longest = max(exact_matches.values())
        selected = [rid for rid, size in exact_matches.items() if size == longest]
        if len(selected) == 1:
            return grq.get("Riven", selected[0])

    # 2) 前缀匹配（兜底未完全切掉后缀的情况）
    words = [normalize_name(cand) for cand in candidates]
    prefix_matches: dict[str, int] = {}
    for name, ids in domain.names.items():
        if name and any(word.startswith(name) for word in words):
            for resource_id in ids:
                if kind_ok(resource_id):
                    prefix_matches[resource_id] = max(prefix_matches.get(resource_id, 0), len(name))
    if prefix_matches:
        longest = max(prefix_matches.values())
        selected = [rid for rid, size in prefix_matches.items() if size == longest]
        if len(selected) == 1:
            return grq.get("Riven", selected[0])

    # 3) 编辑距离匹配（使用 rapidfuzz.fuzz.ratio，绕开通用搜索对短中文名的阻塞）
    all_names = tuple(domain.names.keys())
    scores: dict[str, float] = {}
    for cand in candidates:
        key = normalize_name(cand)
        if len(key) < 2:
            continue
        for matched_name, score, _ in process.extract(
            key, all_names, scorer=fuzz.ratio, score_cutoff=70, limit=15
        ):
            for resource_id in domain.names[matched_name]:
                if kind_ok(resource_id):
                    scores[resource_id] = max(scores.get(resource_id, 0.0), float(score))

    if scores:
        ranked = sorted(scores.items(), key=lambda item: (-item[1], item[0]))
        best_id, best_score = ranked[0]
        second_score = ranked[1][1] if len(ranked) > 1 else 0.0
        if best_score >= 75 and (
            len(ranked) == 1 or best_score - second_score >= 8 or best_score >= 88
        ):
            return grq.get("Riven", best_id)

    raise UserInputError("无法确定武器名称，请保留武器名称并重新截图。")


def display(attribute, value):
    unit = attribute["unit"]
    if unit == "faction":
        return f"×{1 + value:.2f}"
    return f"{value:+.1f}" + ("" if unit == "flat" else unit)


class RivenAnalysisService:
    def __init__(self, ocr):
        self.ocr = ocr
        self.values = RivenValuesService()

    async def query(self, image, arguments=""):
        arguments = arguments.strip()
        rank = None
        if arguments:
            match = re.fullmatch(r"([0-8])级", arguments)
            if arguments == "满级":
                rank = 8
            elif match:
                rank = int(match[1])
            else:
                raise UserInputError("用法：分析 [满级/0级至8级]，附上或引用一张紫卡图片。")
        return await self.ocr.recognize(image, lambda rows: self.analyze(rows, rank))

    def analyze(self, rows, forced_rank=None):
        header, records = parse_stats(text_rows(rows))
        # 先根据识别出的词条推算兼容武器类别集合，辅助武器名消歧。
        allowed_kinds = set(CLASS_NAMES)
        for record in records:
            coeffs = record["attribute"]["coefficients"]
            compatible = {k for k in CLASS_NAMES if coeffs.get(k) is not None}
            if compatible:
                allowed_kinds &= compatible
        weapon = weapon_from_header(header, allowed_kinds or None)
        kind = _weapon_kind(weapon)
        if kind not in CLASS_NAMES:
            raise UserInputError("暂缺该武器类型的数值资料。")
        family = self.values.family(weapon)
        if not family:
            raise UserInputError("暂缺该武器的完整资料，请更新资源。")
        # 按系数及显示方向判断增益；派系倍率先扣除基准 1。
        for record in records:
            attribute = record["attribute"]
            if attribute["unit"] == "faction":
                if not record["factor"]:
                    raise UserInputError("派系伤害倍率未能识别，请重新截图。")
                record["value"] -= 1
            coefficient = attribute["coefficients"].get(kind)
            if coefficient is None:
                raise UserInputError("识别到不符合武器类型的词条，请重新截图。")
            direction = coefficient * (-1 if attribute["inverse"] else 1)
            record["positive"] = record["value"] * direction > 0
            if not attribute["positive" if record["positive"] else "negative"] or (
                kind == "melee" and attribute["id"] == "Visi" and not record["positive"]
            ):
                raise UserInputError("识别到不符合武器类型的词条，请重新截图。")
        positives = sum(r["positive"] for r in records)
        layout = f"{positives}+{len(records) - positives}"
        if layout not in self.values.rules["layouts"]:
            raise UserInputError("词条数量或正负号未能识别，请重新截图。")
        ordinary, spliced = self.values.attributes(family[0], weapon, family, layout, kind)
        available = {a.name.split("（")[0] for a in [*ordinary, *spliced]}
        for record in records:
            name = record["attribute"]["name"]
            if name not in available and not (
                kind == "melee" and record["attribute"]["id"] in {"Croni", "Crita"}
            ):
                raise UserInputError("词条与武器不符，请重新截图。")
        multipliers = self.values.rules["layouts"][layout]
        disposition = self.values.rules["disposition"]
        candidates = []
        for rank in [forced_rank] if forced_rank is not None else range(9):
            means = [
                numerical_value(
                    r["attribute"], kind, multipliers[0 if r["positive"] else 1], disposition, rank
                )
                for r in records
            ]
            if all(
                abs(r["value"] - mean) <= abs(mean) * 0.1 + 0.5 * 10 ** -r["digits"] + 0.00001
                for r, mean in zip(records, means)
            ):
                candidates.append((rank, means))
        if not candidates:
            raise UserInputError(
                "数值超出正常范围，请确认截图清晰、词条完整，且不是已装备后的面板。"
            )
        if len(candidates) != 1:
            raise UserInputError(
                "仅凭图片无法确定强化等级，请发送“分析 满级”或“分析 0级”等并附上图片。"
            )
        rank, means = candidates[0]
        output = []
        entries = []
        for record, mean in zip(records, means):
            delta = (abs(record["value"]) / abs(mean) - 1) * 100
            score = delta if record["positive"] else -delta
            grade = "FEDCBAS"[bisect_right([-7, -4, -1, 1, 4, 7], score)]
            attribute = record["attribute"]
            name = attribute["name"]
            actual_text = display(attribute, record["value"])
            mean_text = display(attribute, mean)
            delta_text = f"{delta:+.2f}%"
            output.append([name, actual_text, mean_text, delta_text, grade])
            entries.append(
                RivenAnalysisEntry(
                    name=name,
                    actual=actual_text,
                    mean=mean_text,
                    delta=delta_text,
                    grade=grade,
                    positive=bool(record["positive"]),
                    favorable=score >= 0,
                )
            )
        return Card(
            title=weapon.name(),
            source="紫卡分析",
            analysis_mode=True,
            analysis_entries=entries,
            sections=[
                Section(
                    title=f"{rank}级",
                    columns=["词条", "识别数值", "基准数值", "偏离数值", "预估评级"],
                    rows=output,
                )
            ],
        )
