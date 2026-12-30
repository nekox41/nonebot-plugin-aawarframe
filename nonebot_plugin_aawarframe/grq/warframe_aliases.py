"""Maintainer-confirmed Chinese Warframe nicknames, bound to exact game identities."""

import csv
from collections import defaultdict
from collections.abc import Iterable
from functools import lru_cache
from pathlib import Path

from .normalizer import normalize_name

ALIASES_FILE = Path(__file__).resolve().parents[1] / "assets" / "warframe_aliases.csv"


@lru_cache(maxsize=1)
def confirmed_warframe_aliases() -> tuple[tuple[str, str], ...]:
    """Read the single maintained source; never infer aliases from fuzzy names."""
    rows = []
    seen = set()
    with ALIASES_FILE.open(encoding="utf-8", newline="") as source:
        for alias, english in csv.reader(source):
            alias, english = alias.strip(), english.strip()
            key = normalize_name(alias)
            if not key or not english or key in seen:
                raise ValueError("战甲别名为空或重复：" + alias)
            seen.add(key)
            rows.append((alias, english))
    return tuple(rows)


@lru_cache(maxsize=1)
def reserved_warframe_alias_keys() -> frozenset[str]:
    # Reserve explicit Prime spellings even if the game has not released that
    # variant yet, so a missing match cannot fall through to an unrelated item.
    return frozenset(
        normalize_name(word)
        for alias, _ in confirmed_warframe_aliases()
        for word in (alias, alias + "P", alias + " Prime")
    )


def warframe_aliases_by_id(
    frames: Iterable[tuple[str, str, bool]],
) -> dict[str, tuple[str, ...]]:
    """Return aliases for unique WFCD Warframes (id, English name, isPrime).

    Input is explicitly category-filtered by both callers. An exact base ID is
    required, and P/Prime aliases are generated only for an existing, unique,
    verified Prime variant; a missing base/variant is not fabricated.
    """
    names = defaultdict(list)
    for item_id, name, prime in frames:
        if name:
            names[(name.casefold(), prime)].append(item_id)
    result = defaultdict(list)
    for alias, english in confirmed_warframe_aliases():
        base = names.get((english.casefold(), False), ())
        if len(base) != 1:
            continue
        result[base[0]].append(alias)
        prime = names.get((f"{english} Prime".casefold(), True), ())
        if len(prime) == 1:
            result[prime[0]].extend((alias + "P", alias + " Prime"))
    return {item_id: tuple(aliases) for item_id, aliases in result.items()}
