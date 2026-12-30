# 作用：校验仲裁排期，统一星图节点信息及仲裁初始属性。
# 编写日期：2026-11-14
# 作者：Aameow

import re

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
    "convoy": "护送",
    "mt_convoy": "护送",
}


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


def prepare_nodes(existing, regions, schedule, tiers, descriptions):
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
            "missionName": mission_fallback(mission_name),
            "faction": faction,
            "factionName": descriptions["factions"].get(
                faction, old.get("factionName") or faction or "无派系"
            ),
            "arbitration": {"grade": tiers.get(key, "F"), "vitus_per_minute": 0}
            if key in eligible
            else None,
        }
    missing = eligible - result.keys()
    if missing:
        raise ValueError("仲裁节点资料缺失：" + ",".join(sorted(missing)))
    return result
