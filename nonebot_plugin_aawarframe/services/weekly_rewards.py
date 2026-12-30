"""Verified weekly display identities; no internal export keys should appear on the poster."""

import re
from datetime import datetime, timedelta

from ..localization.resolver import node_info
from ..models.worldstate import parse_date
from .weekly import item_name

# Export pack ids are not display strings and some have no standalone catalogue entry.
# Quantities refer to what the pack grants, not the number of packs.
CALENDAR = {
    "CalendarArtifactPack": ("随机赋能", "Arcane", 1),
    "CalendarMajorArtifactPack": ("随机赋能", "Arcane", 2),
    "CalendarRivenPack": ("随机裂罅 Mod", "Riven Mod", 1),
    "CalendarVosforPack": ("荧尘", "Vosfor", 200),
    "CircuitSilverSteelPathFusionBundle": ("内融核心", "Endo", 6000),
    "CalendarKuvaBundleLarge": ("赤毒", "Kuva", 6000),
    "WeaponPrimaryArcaneUnlocker": ("主要武器赋能槽连接器", "Primary Arcane Adapter", 1),
    "WeaponSecondaryArcaneUnlocker": ("次要武器赋能槽连接器", "Secondary Arcane Adapter", 1),
    "UtilityUnlocker": ("战甲特殊功能槽连接器", "Exilus Warframe Adapter", 1),
    "WeaponUtilityUnlockerBlueprint": ("武器特殊功能槽连接器蓝图", "Exilus Weapon Adapter", 1),
    "OrokinReactorBlueprint": ("奥罗金反应堆蓝图", "Orokin Reactor", 1),
    "ArchonCrystalAmar": ("深红执刑官源力石", "Crimson Archon Shard", 1),
    "ArchonCrystalBoreal": ("蔚蓝执刑官源力石", "Azure Archon Shard", 1),
    "ArchonCrystalNira": ("琥珀执刑官源力石", "Amber Archon Shard", 1),
    "Forma": ("Forma", "Forma", 1),
    "FormaAuraBlueprint": ("全能 Forma 蓝图", "Omni Forma", 1),
    "ArchonCrystalOrange": ("黄玉执刑官源力石", "Topaz Archon Shard", 1),
    "WeaponMeleeArcaneUnlocker": ("近战武器赋能槽连接器", "Melee Arcane Adapter", 1),
    "OrokinCatalystBlueprint": ("奥罗金催化剂蓝图", "Orokin Catalyst", 1),
}
NAMES = {
    "Veiled Riven Cipher": "裂罅破解器",
    "Riven Splicer": "裂罅熔接器",
    "Omni Forma": "全能 Forma",
    "3 Day Credit Booster": "3 天现金加成",
    "3 Day Mod Drop Chance Booster": "3 天 Mod 掉落几率加成",
    "Exilus Warframe Adapter": "战甲特殊功能槽连接器",
    "Tauforged Crimson Archon Shard": "深红执刑官 Tau 融造源力石",
    "Crimson Archon Shard": "深红执刑官源力石",
    "Vosfor Cache": "荧尘",
    "Vosfor": "荧尘",
    "Kuva": "赤毒",
    "Credits": "现金",
    "Endo": "内融核心",
    "Maphica": "怒火核",
    "Ignia": "热火核",
    "Arcane Aegis": "赋能·神盾",
    "Arcane Resistance": "赋能·抗毒",
    "Arcane Fury": "赋能·狂怒",
    "Secondary Arcane Adapter": "次要武器赋能槽连接器",
    "Steel Essence": "钢铁精华",
    "Melee Riven Mod": "近战裂罅 Mod",
    "Shotgun Riven Mod": "霰弹枪裂罅 Mod",
    "Primary Debilitate": "主要·衰变",
    "Primary Overcharge": "主要·过载",
    "Arcane Concentration": "赋能·专注",
}


def vendor_name(name, localize):
    return NAMES.get(name) or localize(name)


def quantity(n):
    return f"×{n:,}" if n > 1 else ""


def current(rows, now):
    valid = [r for r in rows if parse_date(r["Activation"]) <= now < parse_date(r["Expiry"])]
    return valid[0] if len(valid) == 1 else {}


def calendar_rows(snapshot, now):
    rows, art = [], {}
    for day in current(snapshot.data.get("KnownCalendarSeasons", []), now).get("Days", []):
        goods = []
        for event in day.get("events", []):
            path = event.get("reward")
            if event.get("type") != "CET_REWARD" or not path:
                continue
            name, key, count = CALENDAR.get(path.rsplit("/", 1)[-1], ("", "", 1))
            if not name:
                translated = item_name(path)
                # Never expose an internal CamelCase id as a translation.
                if re.search(r"[\u3400-\u9fff]", translated):
                    name, key = translated, path
                else:
                    name = "奖励待确认"
            label = name + (" " + quantity(count) if count > 1 else "")
            if key:
                art[label] = key
            goods.append(label)
        if goods:
            dt = datetime(1999, 1, 1) + timedelta(days=day["day"] - 1)
            rows.append([f"{dt.month:02d}.{dt.day:02d}", *goods])
    return rows, art


def circuit_rows(snapshot, now):
    from .circuit import weapon_name

    rows, art = [], {}
    for cat in current(snapshot.data.get("EndlessXpSchedule", []), now).get("CategoryChoices", []):
        if cat.get("Category") not in {"EXC_NORMAL", "EXC_HARD"}:
            continue
        for key in cat.get("Choices", []):
            name = key if cat["Category"] == "EXC_NORMAL" else weapon_name(key)
            rows.append([name])
            art[name] = key
    return rows, art


def clan_region_name(path: str) -> str:
    # DeepSpace is the public export identifier for Veil Proxima.
    return (
        "面纱比邻星"
        if path.endswith("/DeepSpace")
        else node_info(path).get("systemName") or item_name(path)
    )


def clan_rows(data):
    place = clan_region_name(data.get("BonusRegion", ""))
    rows, art = ([[place]] if place and (re.search(r"[\u3400-\u9fff]", place)) else []), {}
    for r in data.get("Rewards", []):
        ref = r["Reward"]
        count = int(r["ItemCount"])
        ident = ref.rsplit("/", 1)[-1]
        fixed = {
            "UncommonFusionBundle": ("内融核心", "Endo", 50),
            "SyndicateTeamHealTotem": ("团队生命补给（大型）", "Large Squad Health Restore", 1),
            "GenericLensOstronBlueprint": ("夜灵晶体蓝图", "Eidolon Lens", 1),
            "Kuva": ("赤毒", "Kuva", 1),
        }
        if m := re.search(r"/Credits/(\d+)Credits$", ref):
            n, key, unit = "现金", "Credits", int(m[1])
        elif ident in fixed:
            n, key, unit = fixed[ident]
        else:
            n, key, unit = item_name(ref), ref, 1
            if n == ident:
                n = "未辨识奖励"
        rows.append([n, quantity(count * unit), f"{r['PointThreshold']:,}"])
        art[n] = key
    return rows, art


# Human-reported aggregate; do not assign these to specific floors. The two sources
# (MediaWiki dated table or short-lived community evidence) must never cross UTC weeks.
DESCENDIA_REPORTS = {
    "2026-12-28": {
        "source": "https://www.reddit.com/r/Warframe/comments/1yvfeh3/weekly_missionsrewards/",
        # Count actual reward claims, not distinct item names. Steel lists only
        # two common claims (2 x 75 Ignia); the third common reward is unreported.
        "coverage": ((10, 10), (9, 10)),
        "normal": [
            ("Credits", 90000, False),
            ("Endo", 2500, False),
            ("Vosfor", 50, False),
            ("Maphica", 5, False),
            ("Arcane Aegis", 1, False),
            ("Arcane Resistance", 1, False),
            ("Arcane Fury", 3, False),
            ("Secondary Arcane Adapter", 1, False),
        ],
        "steel": [
            ("Ignia", 150, False),
            ("Steel Essence", 25, False),
            ("Melee Riven Mod", 1, False),
            ("Primary Debilitate", 1, False),
            ("3 Day Mod Drop Chance Booster", 1, False),
            ("Primary Overcharge", 1, False),
            ("Arcane Concentration", 3, False),
            ("Omni Forma", 1, True),
        ],
    }
}


def descent_evidence_status(start):
    """Only dated, manually reconciled aggregates may claim complete coverage."""
    record = DESCENDIA_REPORTS.get(start.date().isoformat(), {})
    if not record.get("normal") or not record.get("steel") or not record.get("coverage"):
        return False, ""
    gaps = []
    for mode, (verified, expected) in zip(("普通", "钢铁"), record["coverage"], strict=True):
        if not 0 <= verified <= expected or not expected:
            return False, ""
        if verified < expected:
            gaps.append(f"{mode}路线：有 {expected - verified} 份奖励未核实。")
    return not gaps, " ".join(gaps)


def descent_rows(start, dated_floors, localize, *, complete=False):
    groups = [[], []]
    for _, pair in sorted(dated_floors.items()):
        for idx, entry in enumerate(pair):
            if entry:
                groups[idx].append(entry)
    evidence = DESCENDIA_REPORTS.get(start.date().isoformat())
    if evidence and not complete and evidence.get("normal") and evidence.get("steel"):
        # A partial floor table and a community aggregate are differently scoped
        # observations of the same rewards. Never add them together or silently
        # replace only one complete route with a known-incomplete total.
        groups = [evidence["normal"], evidence["steel"]]
    rows, art = [], {}
    for mode, entries in zip(("普通", "钢铁"), groups):
        sums = {}
        for name, count, bp in entries:
            sums[(name, bp)] = sums.get((name, bp), 0) + count
        for (name, bp), count in sums.items():
            label = vendor_name(name, localize) + (" 蓝图" if bp else "")
            rows.append([mode, label, quantity(count)])
            art[label] = name
    return rows, art
