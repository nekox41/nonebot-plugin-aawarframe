"""One public weekly almanac. Account-specific progress and unchanging chores do not belong here."""

import asyncio
import json
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path

from ..infrastructure.atomic_file import write_atomic
from ..infrastructure.cache import AsyncTTLCache
from ..models.common import Card, DataStatus, Section, Snapshot, utcnow
from ..models.worldstate import parse_date
from .archimedea import build_archimedea
from .nightwave import build_nightwave
from .operations import build_sortie
from .steel_path import build_steel_path
from .weekly import week_bounds
from .weekly_rewards import calendar_rows, circuit_rows, clan_rows, descent_rows

log = logging.getLogger(__name__)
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
    "鸟三商店",
    "娜塔喀萨商店",
)


def summarize(title, source):
    if source.status != DataStatus.OK:
        return [], {}
    rows, art = [], {}
    if title == "执刑官猎杀":
        b = source.operation_board
        if b:
            if b.reward:
                rows.append([b.reward])
                art[b.reward] = {
                    "琥珀执刑官源力石": "Amber Archon Shard",
                    "深红执刑官源力石": "Crimson Archon Shard",
                    "蔚蓝执刑官源力石": "Azure Archon Shard",
                }.get(b.reward, b.reward)
            missions = [t.mission for t in b.tasks if t.number in (1, 2)]
            if missions:
                rows.append([" → ".join(missions)])
    elif title in {"时光科研", "深层科研"}:
        for sec in source.sections:
            # Global risks/deviations; the player's gear and individual loadout do not belong here.
            if sec.title == "个人变量":
                continue
            # Each condition is a typed chip. Keep hierarchy and a human-sized display line.
            mission = sec.title.partition(" · ")[0]
            if title == "深层科研" and mission.endswith(". 防御"):
                mission = mission.removesuffix("防御") + "镜像防御"
            rows.append([mission, *(category + "：" + name for category, name, *_ in sec.rows)])
    elif title == "午夜电波":
        for sec in source.sections:
            if sec.title in {"每周任务", "精英每周任务"}:
                for r in sec.rows:
                    if r[-1] != "常驻":
                        rows.append([r[0], r[1], r[2] + " 声望"])
    elif title == "钢铁之路商店":
        for sec in source.sections:
            if sec.title == "本周":
                for item, cost in sec.rows:
                    rows.append([item, cost + " 钢铁精华"])
                    art[item] = "Shotgun Riven Mod" if "霰弹枪" in item and "裂罅" in item else item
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
        render_cache_until=end,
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
            return [], {}
        return clan_rows(selected[0])

    builders = {
        "执刑官猎杀": lambda: build_sortie(snapshot, now, archon=True),
        "深层科研": lambda: build_archimedea(snapshot, "CT_LAB", now),
        "时光科研": lambda: build_archimedea(snapshot, "CT_HEX", now),
        "午夜电波": lambda: build_nightwave(snapshot, now),
        "钢铁之路商店": lambda: build_steel_path(Snapshot(data={}, source="固定八周轮换"), now),
        "言录使商店": lambda: shop,
    }
    for title in SECTIONS:
        rows, art, cached = [], {}, False
        try:
            if title == "鸟三商店":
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
                if descent_rewards and descent_rewards[0] == end:
                    _, rows, art = descent_rewards
                if not rows:
                    # Curated evidence is dated, and never survives the next weekly reset.
                    rows, art = descent_rows(start, {}, lambda name: name)
            elif title in {"双衍王境回廊", "氏族周奖励", "1999 日历"}:
                if snapshot:
                    rows, art = (
                        {
                            "双衍王境回廊": lambda: circuit_rows(snapshot, now),
                            "氏族周奖励": clan,
                            "1999 日历": lambda: calendar_rows(snapshot, now),
                        }[title]
                    )()
                    cached = snapshot.stale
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
    # A temporarily partial edition is never pinned for a whole week.
    if any(
        s.notes or not s.rows or any("待确认" in c or "暂缺" in c for r in s.rows for c in r)
        for s in card.sections
    ):
        card.render_cache_until = min(card.render_cache_until, now + timedelta(minutes=3))
    return card


class WeeklyReport:
    VERSION = 4
    RECHECK = timedelta(hours=6)

    def __init__(self, provider, vendors, now=utcnow, directory=None):
        self.provider, self.vendors, self.now = provider, vendors, now
        self.directory = Path(directory) if directory is not None else None
        self.cache = AsyncTTLCache[Snapshot](self.RECHECK.total_seconds(), 0, max_entries=2)

    def _stored(self, start, end, now):
        if not self.directory:
            return None
        try:
            file = self.directory / "edition.json"
            if not 0 < file.stat().st_size < 400_000:
                return None
            obj = json.loads(file.read_bytes())
            if obj["version"] != self.VERSION:
                return None
            card = Card.model_validate({**obj["card"], "render_cache_until": obj["complete_until"]})
            if (
                card.weekly_report
                and card.rotation_expiry == end
                and card.render_cache_until == end
                and start <= card.fetched_at <= now < card.fetched_at + self.RECHECK
            ):
                return card
        except (OSError, ValueError, TypeError, KeyError):
            pass
        return None

    async def query(self):
        now = self.now()
        start, end = week_bounds(now)
        valid = [0.0]

        async def load():
            current = self.now()
            card = await asyncio.to_thread(self._stored, start, end, current)
            if card is None:
                card = await self._query()
                if (
                    self.directory
                    and card.rotation_expiry == end
                    and card.render_cache_until == end
                    and self.now() < end
                ):
                    try:
                        payload = json.dumps(
                            {
                                "version": self.VERSION,
                                "complete_until": end.isoformat(),
                                "card": card.model_dump(mode="json"),
                            },
                            ensure_ascii=False,
                        ).encode()
                        await asyncio.to_thread(
                            write_atomic, self.directory / "edition.json", payload
                        )
                    except OSError:
                        pass
            current = self.now()
            until = min(end, card.fetched_at + self.RECHECK, card.render_cache_until or end)
            valid[0] = max(0.0, (until - current).total_seconds())
            return Snapshot(data=card, source="weekly")

        snap = await self.cache.get((start, self.VERSION), load, ttl=lambda: valid[0])
        # Do not leak a Sunday payload across reset when a source response was in flight.
        if self.now() >= end:
            return await self.query()
        return snap.data

    async def close(self):
        await self.cache.close()

    async def _query(self):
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
