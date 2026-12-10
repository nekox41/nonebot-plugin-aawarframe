"""Translate item names from the bundled WFCD Warframe Items snapshot."""

import gzip
import json
import re
from collections import defaultdict
from functools import lru_cache
from pathlib import Path

from rapidfuzz import process
from rapidfuzz.distance import Levenshtein

from ..grq.normalizer import normalize_name, qualifiers
from ..localization.resources import ASSETS
from ..models.errors import UserInputError


@lru_cache(maxsize=1)
def _names(snapshot_path: Path):
    # Use the WFCD snapshot directly because the unified registry merges Market names.
    indexes = {"en": defaultdict(set), "zh-hans": defaultdict(set)}
    with gzip.open(snapshot_path, "rt", encoding="utf-8") as source:
        rows = json.load(source)["resources"]
    for row in rows:
        english = row["names"].get("en")
        chinese = row["names"].get("zh-hans")
        if english and chinese:
            indexes["en"][normalize_name(english)].add(chinese.replace("·", ""))
            indexes["zh-hans"][normalize_name(chinese)].add(english)
    return indexes


def translate_item(value: str) -> str:
    value = value.strip()
    key = normalize_name(value)
    if not key or len(value) > 120:
        raise UserInputError("用法：翻译 <中文或英文物品名>")

    source = "zh-hans" if re.search(r"[\u3400-\u9fff]", value) else "en"
    names = _names(ASSETS / "grq/items.json.gz")[source]
    matches = names.get(key)
    if matches is None and len(key) >= 3:
        group = qualifiers(key)
        choices = (name for name in names if qualifiers(name) == group)
        distances = process.extract(
            key,
            choices,
            scorer=Levenshtein.distance,
            score_cutoff=min(3, len(key) // 3),
            limit=None,
        )
        if distances:
            closest = distances[0][1]
            matches = {
                translation
                for name, distance, _ in distances
                if distance == closest
                for translation in names[name]
            }

    if not matches:
        raise UserInputError("未找到这个物品的中英文名称，请检查拼写或使用完整名称。")
    if len(matches) > 1:
        raise UserInputError("找到多个物品，请使用完整名称：" + "、".join(sorted(matches)[:5]))
    return next(iter(matches))
