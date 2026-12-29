"""One public weekly almanac. Account-specific progress and unchanging chores do not belong here."""

import asyncio
import logging
import re
from datetime import UTC, datetime, timedelta

from ..models.common import Card, DataStatus, Section, Snapshot, utcnow
from ..models.worldstate import parse_date
from .archimedea import build_archimedea
from .calendar import build_calendar
from .circuit import build_circuit
from .clan import build_clan
from .nightwave import build_nightwave
from .operations import build_sortie
from .steel_path import build_steel_path
from .weekly import week_bounds

log = logging.getLogger(__name__)
TYPES = {
    "INFESTED_SALVAGE": "感染体 回收",
    "INTERCEPTION": "拦截",
    "ALCHEMY": "炼金",
    "LOOT_CREATURES": "寻宝生物",
    "COLLECTION": "收集",
    "DEFENSE": "防御",
    "PROTOFRAME": "原型战甲",
    "EXCAVATION": "挖掘",
    "BOSS": "首领",
    "SABOTAGE_DEFENSE": "破坏防御",
    "UNIQUE": "特殊挑战",
    "SHRINE_DEFENSE": "祭坛防御",
    "PRESURE_GAUGE": "压力计",
    "SABOTAGE_HIVE": "清巢",
    "EXTERMINATE": "歼灭",
    "MIMICS": "拟态",
    "BREAK_TARGETS": "击破目标",
    "SURVIVAL": "生存",
    "MOBILE_DEFENSE": "移动防御",
}
SECTIONS = (
    "执刑官猎杀",
    "深层科研",
    "时光科研",
    "沉沦之地",
    "双衍王境回廊",
    "氏族周奖励",
    "1999 日历",
    "午夜电波",
    "钢铁之路商店",
    "言录使商店",
    "鸟三 · 执刑官源力石",
    "娜塔喀萨商店",
)


def readable(value):
    text = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", value)
    return text.replace("_", " ").strip()


def descent(snapshot, now, rewards=None):
    active = [
        x
        for x in snapshot.data.get("Descents", [])
        if parse_date(x["Activation"]) <= now < parse_date(x["Expiry"])
    ]
    if len(active) != 1:
        return []
    seen, lines = set(), []
    for row in active[0].get("Challenges", []):
        index = row.get("Index")
        typ = row.get("Type", "").removeprefix("DT_")
        if type(index) is not int or not 1 <= index <= 21 or index in seen or not typ:
            continue
        seen.add(index)
        # Sanctuary and final boss stages are fixed. Only list them if their current rewards vary.
        drops = (rewards or {}).get(index, [])
        if typ == "PROTOFRAME" and not drops:
            continue
        name = TYPES.get(typ) or readable(typ.title())
        mod = readable(str(row.get("Challenge") or ""))
        lines.append((index, [f"{index:02}  {name}" + (" · " + mod if mod else ""), *drops]))
    return [line for _, line in sorted(lines)]


def summarize(title, source):
    if source.status != DataStatus.OK:
        return [], {}
    rows, art = [], {}
    if title == "执刑官猎杀":
        b = source.operation_board
        if b:
            if b.reward:
                rows.append([b.reward])
                art[b.reward] = b.reward
            missions = [t.mission for t in b.tasks if t.number in (1, 2)]
            if missions:
                rows.append([" → ".join(missions)])
    elif title in {"时光科研", "深层科研"}:
        for sec in source.sections:
            # Global risks/deviations; the player's gear and individual loadout do not belong here.
            if sec.title == "个人变量":
                continue
            grouped = {}
            for category, name, *_ in sec.rows:
                grouped.setdefault(category, []).append(name)
            detail = "；".join(k + "：" + "、".join(v) for k, v in grouped.items())
            rows.append([sec.title, detail or "；".join(sec.notes)])
    elif title == "双衍王境回廊":
        for sec in source.sections:
            current = next((r for r in sec.rows if r[0] == "本周"), None)
            if current:
                for item in current[1].split(" / "):
                    rows.append([item, sec.title.split(" · ")[0]])
                    art[item] = item
    elif title == "午夜电波":
        for sec in source.sections:
            if sec.title in {"每周任务", "精英每周任务"}:
                for r in sec.rows:
                    if r[-1] != "常驻":
                        rows.append([r[0], r[1], r[2] + " 声望"])
    elif title == "1999 日历":
        for sec in source.sections:
            for date, kind, event in sec.rows:
                if "奖励" in kind:
                    rows.append([date, event])
                    for item in event.splitlines():
                        art[item] = item
    elif title == "氏族周奖励":
        for sec in source.sections:
            if sec.title.startswith("本周"):
                rows.append([sec.title.partition(" · ")[2]])
                for item, count, points in sec.rows:
                    rows.append([item, "×" + count, points + " 积分"])
                    art[item] = item
    elif title == "钢铁之路商店":
        for sec in source.sections:
            if sec.title == "本周":
                for item, cost in sec.rows:
                    rows.append([item, cost + " 钢铁精华"])
                    art[item] = item
    elif title == "言录使商店":
        for sec in source.sections:
            for item, count, cost in sec.rows:
                rows.append([item, "×" + count, cost + " 苦栓"])
        art = source.art_keys
    return rows, art


def report_card(snapshot, shop, now, nata=None, descent_rewards=None):
    start, end = week_bounds(now)
    card = Card(
        title="始源星系周报",
        source="Digital Extremes · Warframe Wiki",
        weekly_report=True,
        fetched_at=now,
        rotation_expiry=end,
        render_cache_until=min(end, now + timedelta(minutes=5)),
    )
    # A saved pre-reset world-state must not be interpreted as the new week, even
    # when a section has no embedded timestamps (e.g. clan WeekCount).
    if snapshot:
        try:
            timestamp = parse_date(snapshot.data.get("Time", snapshot.fetched_at))
            if not (start <= timestamp < end and start <= snapshot.fetched_at < end):
                snapshot = None
        except (ValueError, TypeError, KeyError, OverflowError, OSError):
            snapshot = None

    def clan():
        # DE sends up to two periods, not necessarily with the active one first.
        week = (start - datetime(2014, 2, 10, tzinfo=UTC)).days // 7
        selected = [
            x
            for x in snapshot.data.get("WeeklyVaultBonusRewards", [])
            if x.get("WeekCount") == week
        ]
        if len(selected) != 1:
            return None
        snap = snapshot.model_copy(update={"data": {"WeeklyVaultBonusRewards": selected}})
        return build_clan(snap, now)

    builders = {
        "执刑官猎杀": lambda: build_sortie(snapshot, now, archon=True),
        "深层科研": lambda: build_archimedea(snapshot, "CT_LAB", now),
        "时光科研": lambda: build_archimedea(snapshot, "CT_HEX", now),
        "双衍王境回廊": lambda: build_circuit(snapshot, now),
        "氏族周奖励": clan,
        "1999 日历": lambda: build_calendar(snapshot, now),
        "午夜电波": lambda: build_nightwave(snapshot, now),
        "钢铁之路商店": lambda: build_steel_path(Snapshot(data={}, source="固定八周轮换"), now),
        "言录使商店": lambda: shop,
    }
    for title in SECTIONS:
        rows, art, cached = [], {}, False
        try:
            if title == "鸟三 · 执刑官源力石":
                i = (start - datetime(2022, 9, 12, tzinfo=UTC)).days // 7 % 3
                label = ("蔚蓝执刑官源力石", "琥珀执刑官源力石", "深红执刑官源力石")[i]
                rows = [[label, "30,000 科维兽声望"]]
                art[label] = ("Azure Archon Shard", "Amber Archon Shard", "Crimson Archon Shard")[i]
            elif title == "娜塔喀萨商店":
                if nata and nata.rotation_expiry == end:
                    rows = nata.sections[0].rows
                    art = nata.art_keys
                    cached = nata.stale
            elif title == "沉沦之地":
                drops = {}
                if descent_rewards and descent_rewards[0] == end:
                    _, drops, art = descent_rewards
                rows = (
                    descent(snapshot, now, drops)
                    if snapshot
                    else [[f"{n:02} 层", *v] for n, v in sorted(drops.items())]
                )
                cached = bool(snapshot and snapshot.stale)
            elif snapshot or title in {"钢铁之路商店", "言录使商店"}:
                source = builders[title]()
                if source:
                    expiry = (
                        source.rotation_expiry
                        or source.archimedea_expiry
                        or (source.operation_board.expiry if source.operation_board else None)
                    )
                    if (not expiry or expiry > now) and (title != "言录使商店" or expiry == end):
                        rows, art = summarize(title, source)
                        cached = source.stale
                        if expiry:
                            card.render_cache_until = min(expiry, card.render_cache_until)
            section = Section(
                title=title,
                rows=rows,
                notes=(["暂用本周缓存。"] if cached else []) if rows else ["本周数据暂缺。"],
            )
        except (TypeError, ValueError, AttributeError, IndexError, KeyError):
            log.warning("Weekly report section unavailable: %s", title, exc_info=True)
            section = Section(title=title, notes=["本周数据暂缺。"])
        card.sections.append(section)
        card.art_keys.update(art)
    return card


class WeeklyReport:
    def __init__(self, provider, vendors, now=utcnow):
        self.provider, self.vendors, self.now = provider, vendors, now

    async def query(self):
        async def attempt(call):
            try:
                async with asyncio.timeout(12):
                    return await call()
            except Exception:
                log.warning("Weekly report source unavailable", exc_info=True)

        world, shop, nata, floors = await asyncio.gather(
            attempt(self.provider.fetch),
            attempt(lambda: self.vendors.query("acrithis_shop")),
            attempt(self.vendors.natahgasa),
            attempt(lambda: self.vendors.descendia()),
        )
        return await asyncio.to_thread(report_card, world, shop, self.now(), nata, floors)
