"""One public weekly almanac. Account-specific progress and unchanging chores do not belong here."""

import asyncio
import json
import logging
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

from ..infrastructure.atomic_file import write_atomic
from ..infrastructure.cache import AsyncTTLCache
from ..models.common import Card, DataStatus, Section, Snapshot, utcnow
from ..models.worldstate import (
    CalendarDay,
    ConquestMission,
    NightwaveChallenge,
    VaultReward,
    parse_date,
)
from .archimedea import build_archimedea
from .nightwave import build_nightwave, challenge_group
from .operations import build_sortie
from .steel_path import build_steel_path
from .weekly import week_bounds
from .weekly_rewards import (
    calendar_rows,
    circuit_rows,
    clan_rows,
    descent_evidence_status,
    descent_rows,
)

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
            rows.append([b.reward or "源力石类型暂缺"])
            if b.reward and "暂缺" not in b.reward:
                art[b.reward] = {
                    "琥珀执刑官源力石": "Amber Archon Shard",
                    "深红执刑官源力石": "Crimson Archon Shard",
                    "蔚蓝执刑官源力石": "Azure Archon Shard",
                }.get(b.reward, b.reward)
            missions = {t.number: t.mission for t in b.tasks if t.number in (1, 2)}
            # Preserve the real ordinal even if the first mission failed to parse.
            rows.append([" → ".join(missions.get(i) or "任务暂缺" for i in (1, 2))])
    elif title in {"时光科研", "深层科研"}:
        for sec in source.sections:
            # Global risks/deviations; the player's gear and individual loadout do not belong here.
            if sec.title == "个人变量":
                continue
            # Each condition is a typed chip. Keep hierarchy and a human-sized display line.
            mission = sec.title.partition(" · ")[0]
            if re.search(r"(?:^|\s)MT_[A-Z_]+$", mission):
                mission = mission.rsplit(" ", 1)[0] + " 任务类型暂缺"
            rows.append(
                [
                    mission,
                    *(
                        category
                        + "："
                        + (name if re.search(r"[\u3400-\u9fff]", name) else "条件名称暂缺")
                        for category, name, *_ in sec.rows
                    ),
                ]
            )
    elif title == "午夜电波":
        for sec in source.sections:
            if sec.title in {"每周任务", "精英每周任务"}:
                for r in sec.rows:
                    if r[-1] != "常驻":
                        rows.append(
                            [
                                "任务名称暂缺" if r[1] == "任务说明暂缺" else r[0],
                                r[1],
                                r[2] + " 声望",
                            ]
                        )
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


def in_week(row, start, end):
    """Require matching UTC week, not just a record whose intervals overlap now."""
    try:
        return parse_date(row["Activation"]) == start and parse_date(row["Expiry"]) == end
    except (ValueError, TypeError, KeyError, OverflowError, OSError):
        return False


def weekly_record(snapshot, field, start, end, kind=None):
    records = snapshot.data.get(field, [])
    matches = [
        row
        for row in records
        if isinstance(row, dict)
        and (kind is None or row.get("Type") == kind)
        and in_week(row, start, end)
    ]
    return matches[0] if len(matches) == 1 else None


def with_field(snapshot, field, data):
    return snapshot.model_copy(update={"data": {**snapshot.data, field: data}})


def public_calendar(snapshot, record, now):
    days, seen, incomplete = [], set(), False
    for raw in record.get("Days", []):
        try:
            day = CalendarDay.model_validate(raw)
            if day.day in seen:
                incomplete = True
                continue
            seen.add(day.day)
            days.append(day.model_dump())
        except (TypeError, ValueError):
            incomplete = True
    source = with_field(snapshot, "KnownCalendarSeasons", [{**record, "Days": days}])
    rows, art = calendar_rows(source, now)
    complete = not incomplete and len(rows) == 6 and all(len(row) == 3 for row in rows)
    return rows, art, complete


def public_circuit(snapshot, record, now):
    cats, complete = [], True
    for category, expected in (("EXC_NORMAL", 3), ("EXC_HARD", 5)):
        candidates = [
            item
            for item in record.get("CategoryChoices", [])
            if isinstance(item, dict) and item.get("Category") == category
        ]
        if len(candidates) != 1:
            complete = False
            continue
        choices = candidates[0].get("Choices", [])
        if not isinstance(choices, list):
            complete = False
            continue
        # Retain only unambiguously named actual choices, not fabricated options.
        valid = list(dict.fromkeys(item for item in choices if isinstance(item, str) and item))
        complete &= len(valid) == len(choices) == expected
        cats.append({"Category": category, "Choices": valid})
    rows, art = circuit_rows(
        with_field(snapshot, "EndlessXpSchedule", [{**record, "CategoryChoices": cats}]), now
    )
    return rows, art, complete


def public_nightwave(snapshot, start, end, now):
    """Filter before translation, so daily/constant/last-week jobs can't enter the poster."""
    season = snapshot.data.get("SeasonInfo") or {}
    eligible, seen, complete = [], set(), True
    counts = {"weekly": 0, "elite": 0}
    for raw in season.get("ActiveChallenges", []):
        try:
            item = NightwaveChallenge.model_validate(raw)
        except (ValueError, TypeError):
            complete = False
            continue
        kind = challenge_group(item)
        key = item.challenge.lower()
        if kind == "daily" or "/seasonweeklypermanent" in key or not in_week(raw, start, end):
            continue
        if key in seen:
            complete = False
            continue
        seen.add(key)
        eligible.append(raw)
        counts[kind] += 1
    source = build_nightwave(
        with_field(snapshot, "SeasonInfo", {**season, "ActiveChallenges": eligible}), now
    )
    # Normal schedules contain two variable weekly and two elite acts.
    # Preserve real items even if this count changes, but don't persist an uncertain edition.
    complete &= counts == {"weekly": 2, "elite": 2}
    complete &= source.status == DataStatus.OK and not source.notes
    return source, complete


def public_clan(snapshot, start):
    week = (start - datetime(2014, 2, 10, tzinfo=UTC)).days // 7
    selected = [
        x
        for x in snapshot.data.get("WeeklyVaultBonusRewards", [])
        if isinstance(x, dict) and x.get("WeekCount") == week
    ]
    if len(selected) != 1:
        return [], {}, False
    item = selected[0]
    rewards, seen, complete = [], set(), True
    for raw in item.get("Rewards", []):
        try:
            reward = VaultReward.model_validate(raw)
            if reward.threshold is None or not reward.count or reward.threshold in seen:
                complete = False
                continue
            seen.add(reward.threshold)
            rewards.append(raw)
        except (ValueError, TypeError):
            complete = False
    rows, art = clan_rows({**item, "Rewards": rewards})
    complete &= len(rewards) == 4 and bool(rows and len(rows[0]) == 1)
    return rows, art, complete


def research_complete(record, source):
    missions = record.get("Missions", [])
    stages = [s for s in source.sections if s.title != "个人变量"]
    if len(missions) != 3 or len(stages) != 3 or source.notes:
        return False
    for raw in missions:
        try:
            mission = ConquestMission.model_validate(raw)
            difficulties = [d.type for d in mission.difficulties]
            if sorted(difficulties) != ["CD_HARD", "CD_NORMAL"]:
                return False
        except (TypeError, ValueError):
            return False
    return not any(any("暂缺" in n for n in stage.notes) for stage in stages)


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
            timestamp = parse_date(snapshot.data["Time"])
            if not (
                start <= timestamp < end
                and timestamp <= now + timedelta(seconds=30)
                and start <= snapshot.fetched_at <= now
            ):
                snapshot = None
        except (ValueError, TypeError, KeyError, OverflowError, OSError):
            snapshot = None

    for title in SECTIONS:
        rows, art, cached, complete = [], {}, False, False
        route_notice = ""
        try:
            if title == "鸟三商店":
                i = (start - datetime(2022, 9, 12, tzinfo=UTC)).days // 7 % 3
                label = ("蔚蓝执刑官源力石", "琥珀执刑官源力石", "深红执刑官源力石")[i]
                rows = [[label, "30,000 科维兽声望"]]
                art[label] = ("Azure Archon Shard", "Amber Archon Shard", "Crimson Archon Shard")[i]
                complete = True
            elif title == "娜塔喀萨商店":
                if nata and nata.rotation_expiry == end and nata.status == DataStatus.OK:
                    rows = nata.sections[0].rows
                    art = nata.art_keys
                    cached = nata.stale
                    complete = bool(rows) and not nata.notes and not nata.sections[0].notes
            elif title == "沉沦之地":
                if descent_rewards and descent_rewards[0] == end:
                    _, rows, art, *status = descent_rewards
                    complete = bool(status[0]) if status else True
                    route_notice = status[1] if len(status) > 1 else ""
                if not rows:
                    # Same-week human reports are useful, but keep checking the upstream table.
                    rows, art = descent_rows(start, {}, lambda name: name)
                    complete, route_notice = descent_evidence_status(start)
                complete &= {r[0] for r in rows} == {"普通", "钢铁"}
            elif title == "双衍王境回廊" and snapshot:
                record = weekly_record(snapshot, "EndlessXpSchedule", start, end)
                if record:
                    rows, art, complete = public_circuit(snapshot, record, now)
                    cached = snapshot.stale
            elif title == "氏族周奖励" and snapshot:
                rows, art, complete = public_clan(snapshot, start)
                cached = snapshot.stale
            elif title == "1999 日历" and snapshot:
                record = weekly_record(snapshot, "KnownCalendarSeasons", start, end)
                if record:
                    rows, art, complete = public_calendar(snapshot, record, now)
                    cached = snapshot.stale
            else:
                source = None
                if title == "执刑官猎杀" and snapshot:
                    record = weekly_record(snapshot, "LiteSorties", start, end)
                    if record:
                        source = build_sortie(
                            with_field(snapshot, "LiteSorties", [record]), now, archon=True
                        )
                        board = source.operation_board
                        complete = bool(
                            board
                            and board.reward
                            and {1, 2}.issubset(t.number for t in board.tasks)
                        )
                elif title in {"深层科研", "时光科研"} and snapshot:
                    kind = "CT_LAB" if title == "深层科研" else "CT_HEX"
                    record = weekly_record(snapshot, "Conquests", start, end, kind)
                    if record:
                        source = build_archimedea(
                            with_field(snapshot, "Conquests", [record]), kind, now
                        )
                        complete = research_complete(record, source)
                elif title == "午夜电波" and snapshot:
                    source, complete = public_nightwave(snapshot, start, end, now)
                elif title == "钢铁之路商店":
                    source = build_steel_path(Snapshot(data={}, source="固定八周轮换"), now)
                    complete = True
                elif title == "言录使商店" and shop and shop.rotation_expiry == end:
                    source = shop
                    complete = not shop.notes and all(not s.notes for s in shop.sections)
                if source:
                    if source.status == DataStatus.OK:
                        rows, art = summarize(title, source)
                        cached = source.stale
                        if source.render_cache_until and source.render_cache_until > now:
                            card.render_cache_until = min(
                                card.render_cache_until, source.render_cache_until
                            )
                    else:
                        complete = False
            # Do not present incomplete entries as a complete authoritative weekly edition.
            unresolved = any(
                any(token in cell for token in ("待确认", "暂缺", "未辨识奖励"))
                for row in rows
                for cell in row
            )
            notes = (
                ["本周数据暂缺。"]
                if not rows
                else ["本周部分数据暂缺。"]
                if not complete or unresolved
                else ["暂用本周缓存。"]
                if cached
                else []
            )
            if rows and route_notice and not complete:
                notes = [route_notice]
            section = Section(title=title, rows=rows, notes=notes)
        except (
            TypeError,
            ValueError,
            AttributeError,
            IndexError,
            KeyError,
            OverflowError,
            OSError,
        ):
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
    VERSION = 5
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
