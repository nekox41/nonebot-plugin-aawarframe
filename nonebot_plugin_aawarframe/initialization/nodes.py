# 作用：校验仲裁排期，统一星图节点信息及仲裁初始属性。
# 编写日期：2026-11-14
# 作者：Aameow

import re

from .arbitration_rankings import BUILTIN, mirror_defense_name, ranking_stats

# Exact region/mode aliases used when the localized export is older than WorldState.
_REGION_FALLBACKS = {
    "fornax": "熔城",
    "perita": "佩里塔",
    "void": "虚空",
    "mercury": "水星",
    "venus": "金星",
    "earth": "地球",
    "mars": "火星",
    "phobos": "火卫一",
    "deimos": "火卫二",
    "ceres": "谷神星",
    "jupiter": "木星",
    "europa": "欧罗巴",
    "saturn": "土星",
    "uranus": "天王星",
    "neptune": "海王星",
    "pluto": "冥王星",
    "eris": "阋神星",
    "sedna": "赛德娜",
    "lua": "月球",
    "zariman": "扎里曼号",
    "kuva fortress": "赤毒要塞",
    "earth proxima": "地球比邻星域",
    "venus proxima": "金星比邻星域",
    "saturn proxima": "土星比邻星域",
    "neptune proxima": "海王星比邻星域",
    "pluto proxima": "冥王星比邻星域",
    "veil proxima": "面纱比邻星域",
}
_MISSION_FALLBACKS = {
    "harvest": "收割",
    "mt_harvest": "收割",
    "convoy": "车队",
    "mt_convoy": "车队",
    "mt_convoy_defense": "车队",
}


# WFCD/warframe-items Node.json (systemName, factionIndex, missionIndex) and
# warframe-worldstate-data factionsData.json cross-reference these two factions.
# Chinese names: Warframe Update 45 official simplified-Chinese patch notes.
# Do not use older browse.wf faction indices here: 10/11 were Duviri/Tenno.
_TAU_FACTIONS = {
    "Fornax": (11, "FC_TAU_SENTIENT", "熔城溺亡帮"),
    "Perita": (10, "FC_DAZANNAH", "污沼派达扎纳"),
}
_TAU_FACTION_LABELS = {code: label for _, code, label in _TAU_FACTIONS.values()}
_TAU_FACTION_LABELS.update({"Fornax Drowners": "熔城溺亡帮", "Sump Dazannah": "污沼派达扎纳"})
_TAU_MISSIONS = {
    0: ("MT_ASSASSINATION", "刺杀"),
    1: ("MT_EXTERMINATION", "歼灭"),
    2: ("MT_SURVIVAL", "生存"),
    7: ("MT_INTEL", "间谍"),
    8: ("MT_DEFENSE", "防御"),
    9: ("MT_MOBILE_DEFENSE", "移动防御"),
    35: ("MT_VOID_CASCADE", "虚空覆涌"),
    48: ("MT_CONVOY_DEFENSE", "车队"),
}


def faction_fallback(value: str) -> str:
    return _TAU_FACTION_LABELS.get(value, value)


def supplement_tau_descriptions(descriptions: dict) -> None:
    for _, code, label in _TAU_FACTIONS.values():
        descriptions["factions"].setdefault(code, label)
    descriptions["mission_types"].setdefault("MT_CONVOY_DEFENSE", "车队")


def wfcd_tau_node(row: dict, localized: dict) -> dict:
    """Convert one exact WFCD node, not a guessed Tau ID range.

    Reuse the same adapter for the build and the local Items catalogue fallback.
    An unrecognised region, faction index or mission index stays unknown.
    """
    key = row.get("uniqueName", "")
    system = row.get("systemName", "")
    if not re.fullmatch(r"TauNode[0-9]+", key) or system not in _TAU_FACTIONS:
        return {}
    name = localized.get("name") or row.get("name")
    if not isinstance(name, str) or not name or name == key:
        return {}
    result = {"name": name, "systemName": region_fallback(localized.get("systemName") or system)}
    index, code, label = _TAU_FACTIONS[system]
    if row.get("factionIndex") == index:
        result.update(faction=code, factionName=label)
    mission = _TAU_MISSIONS.get(row.get("missionIndex"))
    if mission:
        result.update(missionType=mission[0], missionName=mission[1])
    # Fornax's two new modes have named nodes, but the WFCD enum table does
    # not yet identify their MT_* strings. Preserve the verified display name.
    elif system == "Fornax" and row.get("name") in {"Racket", "Mayhem"}:
        result["missionName"] = {"Racket": "黑产", "Mayhem": "作乱"}[row["name"]]
    return result


def merge_tau_node(current: dict, wfcd: dict, key: str) -> dict:
    """Fill holes without overriding an existing authoritative/local mapping."""
    result = dict(current)
    for field, value in wfcd.items():
        # Never attach a base faction label to a conflicting authoritative code.
        if field == "factionName" and result.get("faction") != wfcd.get("faction"):
            continue
        old = result.get(field)
        if not old or (
            isinstance(old, str)
            and (
                old in {key, "未知星球", "未知任务", "未知派系", "无派系", "未知"}
                or old.startswith("节点名称暂缺（Tau ")
            )
        ):
            result[field] = value
        elif field == "factionName" and result.get("faction") == wfcd.get("faction"):
            result[field] = faction_fallback(old)
    return result


def region_fallback(value: str) -> str:
    return _REGION_FALLBACKS.get(value.rsplit("/", 1)[-1].strip().casefold(), value)


def mission_fallback(value: str) -> str:
    return _MISSION_FALLBACKS.get(value.rsplit("/", 1)[-1].strip().casefold(), value)


def parse_schedule(text):
    rows = {}
    for line in text.splitlines():
        if not line.strip():
            continue
        parts = [p.strip() for p in line.split(",")]
        if (
            len(parts) != 2
            or not parts[0].isdigit()
            or not re.fullmatch(r"[A-Za-z]+Node\d+", parts[1])
        ):
            raise ValueError("仲裁时间表应为：Unix 秒时间戳,节点")
        stamp = int(parts[0])
        if stamp % 3600 or stamp in rows:
            raise ValueError("仲裁时间戳必须唯一且为整点")
        rows[stamp] = parts[1]
    result = sorted(rows.items())
    if not result or any(b[0] - a[0] != 3600 for a, b in zip(result, result[1:])):
        raise ValueError("仲裁时间表为空或存在缺失时段")
    return result


def prepare_nodes(existing, regions, schedule, descriptions, *, wfcd_nodes=None):
    eligible = {node for _, node in schedule}
    result = {}
    for key in sorted(existing.keys() | regions.keys()):
        old, raw = existing.get(key, {}), regions.get(key, {})
        mission = raw.get("missionType") or old.get("missionType")
        faction = raw.get("faction", old.get("faction"))
        name = old.get("name") or raw.get("name", key).rsplit("/", 1)[-1]
        region = old.get("systemName") or raw.get("systemName", "").rsplit("/", 1)[-1]
        mission_name = descriptions["mission_types"].get(
            mission, old.get("missionName") or mission or "未知"
        )
        result[key] = {
            "name": region_fallback(name),
            "systemName": region_fallback(region),
            "missionType": mission,
            "missionName": mirror_defense_name(key, mission, mission_fallback(mission_name)),
            "faction": faction,
            "factionName": descriptions["factions"].get(
                faction, old.get("factionName") or faction or "无派系"
            ),
            "arbitration": ranking_stats(
                BUILTIN.get(key)
                if key in BUILTIN and BUILTIN[key].mission_type == mission
                else None
            )
            if key in eligible
            else None,
        }
    # browse.wf's export currently omits the Tau star chart. WFCD's already
    # downloaded Node/i18n catalogue fills those exact IDs in the offline map.
    for key, node in (wfcd_nodes or {}).items():
        current = result.get(
            key,
            {
                "missionType": None,
                "missionName": "未知",
                "faction": None,
                "factionName": "无派系",
                "arbitration": None,
            },
        )
        result[key] = merge_tau_node(current, node, key)
    missing = eligible - result.keys()
    if missing:
        raise ValueError("仲裁节点资料缺失：" + ",".join(sorted(missing)))
    return result
