# Desc: 共用紫卡词条清单、二字缩写、武器限制、数值格式与 OCR 模糊匹配。
# Date: 2026-11-28
# Author: Aameow

import json
import re
import unicodedata
from functools import lru_cache

from rapidfuzz import fuzz, process

from .resources import PACKAGED

# 游戏实际紫卡面板词条文本与历史规则库之间的额外别名映射。
OCR_ATTRIBUTE_ALIASES = {
    "Laci": ("额外连击数几率",),
    "GainCombo": ("几率不获得连击数",),
    "Tempi": ("秒连击持续时间",),
    "Auxi": ("收起时自动装填",),
    "Crita": ("暴击几率（重击时x2）",),
    "Croni": ("射速（弓类武器效果加倍）",),
    "Pleci": ("滑行攻击暴击几",),
    "Visi": ("近战伤害",),
    "Locti": ("攻击范围",),
    "Conci": ("投射物速度",),
    "Proci": ("震地攻击伤害",),
    "Effi": ("对Orokin的伤害",),
    "Exsi": ("对炽蛇军的伤害",),
    "Muti": ("对科腐者的伤害",),
}

# 长词条折行后第二行可能单独出现的尾部片段，仅用于续行归并判定。
OCR_TAIL_FRAGMENTS = {
    "Crita": ("时x2）",),
    "Croni": ("果加倍）",),
}

TRAILING_ANNOTATION = re.compile(r"[（(].*?(?:[）)]|$)")


@lru_cache(maxsize=1)
def attributes():
    data = json.loads((PACKAGED / "riven_stats.json").read_text(encoding="utf-8"))
    return {a["market_slug"]: a for a in data["attributes"]}


def normalize_attribute(value):
    normalized = unicodedata.normalize("NFKC", value)
    return re.sub(r"[\s,，、/]+", "", normalized).casefold()


@lru_cache(maxsize=1)
def attribute_names():
    names = {
        normalize_attribute(name): slug
        for slug, item in attributes().items()
        for name in [item["name"], item["short"], *item.get("short_aliases", []), *item.get("name_aliases", [])]
    }
    return sorted(names.items(), key=lambda item: -len(item[0]))


@lru_cache(maxsize=1)
def ocr_attribute_index():
    """构建用于 OCR 词条匹配的完整候选表与折行尾部片段表。"""
    full_map: dict[str, str] = {}
    tail_map: dict[str, str] = {}
    all_attrs = attributes()
    for slug, item in all_attrs.items():
        for raw in (item["name"], *item.get("name_aliases", []), *OCR_ATTRIBUTE_ALIASES.get(item["id"], ())):
            key = normalize_attribute(raw)
            if key:
                full_map.setdefault(key, slug)
        for raw in OCR_TAIL_FRAGMENTS.get(item["id"], ()):
            key = normalize_attribute(raw)
            if key:
                tail_map.setdefault(key, slug)
    return full_map, tail_map


def match_attribute_fuzzy(text: str, min_score: float = 70.0, *, allow_tail_fragments: bool = False):
    """用编辑距离匹配最接近的紫卡词条，返回 (attribute_dict, score) 或 None。"""
    raw_key = normalize_attribute(text)
    if not raw_key:
        return None
    full_map, tail_map = ocr_attribute_index()
    all_attrs = attributes()

    if raw_key in full_map:
        return all_attrs[full_map[raw_key]], 100.0
    if allow_tail_fragments and raw_key in tail_map:
        return all_attrs[tail_map[raw_key]], 100.0

    queries = [raw_key]
    stripped_key = normalize_attribute(TRAILING_ANNOTATION.sub("", text))
    if stripped_key and stripped_key != raw_key:
        if stripped_key in full_map:
            return all_attrs[full_map[stripped_key]], 100.0
        queries.append(stripped_key)

    best_slug = None
    best_score = 0.0
    candidates = tuple(full_map.keys())
    for query in queries:
        if len(query) < 2:
            continue
        hit = process.extractOne(query, candidates, scorer=fuzz.ratio, score_cutoff=min_score)
        if hit is not None:
            cand_key, score, _ = hit
            if score > best_score:
                best_score = float(score)
                best_slug = full_map[cand_key]
    if best_slug is None:
        return None
    return all_attrs[best_slug], best_score


def match_attributes(value):
    value = normalize_attribute(value)
    result = []
    while value:
        match = next(((name, slug) for name, slug in attribute_names() if value.startswith(name)), None)
        if match is None:
            return None
        name, slug = match
        result.append(slug)
        value = value[len(name):]
    return result


def allowed(attribute, weapon_type, positive):
    kinds = attribute["exclusive_to"]
    kind = {"archmelee": "melee"}.get(weapon_type, weapon_type)
    if kinds and kind not in kinds:
        return False
    return attribute["positive" if positive else "negative"] and not (
        not positive and kind in {"melee", "zaw"} and attribute["id"] == "Visi"
    )


def attribute_value(attribute, value, positive):
    sign = 1 if positive else -1
    if attribute["id"] == "Zeti":
        sign *= -1
    unit = attribute["unit"]
    if unit == "faction":
        return f"×{value:.2f}"
    return f"{sign * abs(value):+.1f}" + ("" if unit == "flat" else unit)
