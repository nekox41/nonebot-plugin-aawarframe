"""Eligibility and stable display projection of whole-week public editions.

Only actual existing public queries belong here; account data, daily rotations,
and mixed daily/weekly cards use the ordinary rendering path.
"""

from dataclasses import dataclass
from datetime import datetime

from ..models.common import Card, DataStatus
from .weekly import week_bounds

PUBLIC_WEEKLY_FEATURES = frozenset(
    {
        "weekly_report",
        "archon",
        "deep",
        "temporal",
        "circuit",
        "incarnons",
        "clan",
        "calendar",
        "steel_path",
        "acrithis_shop",
    }
)

_WEEKLY_TITLES = {
    "无尽回廊 · 每周奖励": "circuit",
    "灵化武器 · 周轮换": "incarnons",
    "氏族每周奖励": "clan",
    "钢铁精华 · 每周兑换": "steel_path",
}
_RESEARCH_TITLES = {"深层科研": "deep", "时光科研": "temporal"}
_ALLOWED_RESEARCH_NOTES = {"无额外条件。"}
_MISSING = ("暂缺", "待确认", "尚未", "无法确认", "未核实", "/Lotus/")


@dataclass(frozen=True)
class PublicWeeklyEdition:
    feature: str
    expiry: datetime
    width: int
    card: Card


def feature_key(card: Card) -> str | None:
    """Identify an existing public weekly card, even if incomplete.

    Reject mixed/ambiguous cards rather than using a title alone to decide
    their storage or authorization scope.
    """
    if (
        card.subscription_notice
        or card.market_board
        or card.riven_market_board
        or card.riven_values_board
        or card.analysis_mode
        or card.analysis_entries
        or card.parts_board
        or card.relic_board
        or card.trend_board
        or card.arbitration_board
        or card.trader_board
        or card.attribute_rows
        or card.command_names
        or card.cycle_items
        or card.fissure_items
        or card.fissure_mode
        or card.bounty_mode
        or card.bounty_items
        or card.bounty_detail
        or card.bounty_challenge_mode
        or card.nightwave_mode
        or card.page_number is not None
        or card.total_pages is not None
    ):
        return None
    flags = (
        card.weekly_report,
        card.weekly_mode,
        bool(card.vendor_kind),
        card.archimedea_mode,
        card.operation_board is not None,
    )
    if sum(flags) != 1:
        return None
    if card.weekly_report:
        return "weekly_report"
    if card.vendor_kind:
        return "acrithis_shop" if card.vendor_kind == "acrithis_shop" else None
    if card.archimedea_mode:
        return _RESEARCH_TITLES.get(card.title)
    if card.operation_board:
        return "archon" if card.operation_board.kind == "archon" else None
    if card.weekly_mode:
        if card.title.startswith("1999 每周日历 · ") or card.title == "1999 每周日历":
            return "calendar"
        return _WEEKLY_TITLES.get(card.title)
    return None


def _is_missing(text: str) -> bool:
    return text.strip() in {"—", ""} or any(marker in text for marker in _MISSING)


def _section_is_complete(card: Card, feature: str) -> bool:
    if card.notes:
        return False
    if feature == "archon":
        board = card.operation_board
        return bool(
            board
            and not _is_missing(board.reward)
            and not _is_missing(board.boss)
            and [task.number for task in board.tasks] == [1, 2, 3]
            and all(not (_is_missing(t.mission) or _is_missing(t.node)) for t in board.tasks)
        )
    if not card.sections:
        return False
    research = feature in {"deep", "temporal"}
    for section in card.sections:
        if section.notes and (
            not research or any(note not in _ALLOWED_RESEARCH_NOTES for note in section.notes)
        ):
            return False
        if not section.rows and not (research and section.notes):
            return False
        for row in section.rows:
            for index, value in enumerate(row):
                # These public tables omit ×1 (not unknown quantity).
                implicit_one = (
                    feature == "weekly_report"
                    and not value.strip()
                    and (
                        (section.title == "沉沦之地" and index == 2)
                        or (section.title in {"娜塔喀萨商店", "氏族周奖励"} and index == 1)
                    )
                )
                if not implicit_one and _is_missing(value):
                    return False
    if research:
        # Exactly three public mission configurations plus globally shared
        # personal modifier *options*; no player's personal progress/loadout.
        return (
            len(card.sections) == 4
            and all(card.sections[n].title.startswith(f"{n + 1}. ") for n in range(3))
            and card.sections[3].title == "个人变量"
            # Since Update 44 the game picks one from each of four
            # modifier buckets. An omitted variable list is incomplete,
            # not evidence of a week with no modifiers.
            and len(card.sections[3].rows) == 4
            and all(len(row) == 3 for row in card.sections[3].rows)
        )
    if feature == "acrithis_shop":
        return (
            len(card.sections) == 1
            and len(card.sections[0].rows) == 5
            and all(len(row) == 3 for row in card.sections[0].rows)
        )
    if feature == "circuit":
        return len(card.sections) == 2 and all(
            len(s.rows) == 2
            and all(len(row) == 2 for row in s.rows)
            and [row[0] for row in s.rows] == ["本周", "下周"]
            for s in card.sections
        )
    if feature == "incarnons":
        return (
            len(card.sections) == 1
            and len(card.sections[0].highlighted_rows) == 1
            and 0 <= card.sections[0].highlighted_rows[0] < len(card.sections[0].rows)
            and all(len(row) == 6 for row in card.sections[0].rows)
        )
    if feature == "clan":
        return len(card.sections) == 2 and all(
            len(s.rows) == 4
            and all(len(row) == 3 for row in s.rows)
            and s.title.startswith(("本周" if i == 0 else "下周") + " · ")
            for i, s in enumerate(card.sections)
        )
    if feature == "steel_path":
        return [s.title for s in card.sections] == ["本周", "下周"] and all(
            len(s.rows) == 1 and len(s.rows[0]) == 2 for s in card.sections
        )
    # Calendar carries the complete season schedule, not today's game day.
    # The report service explicitly marks complete/partial using its deadline.
    return True


def classify(card: Card, now: datetime) -> PublicWeeklyEdition | None:
    """Get a complete current-week shared edition and a copy safe for rendering.

    Expiry must match the UTC week boundary, and provenance must be from
    the current week. Keep fetched_at accurate; callers should exclude it
    from the weekly image key. No stale or partial edition is persisted.
    """
    feature = feature_key(card)
    if (
        feature is None
        or card.stale
        or card.status != DataStatus.OK
        or now.tzinfo is None
        or card.fetched_at.tzinfo is None
    ):
        return None
    start, end = week_bounds(now)
    if not start <= card.fetched_at <= now < end:
        return None
    if feature == "archon":
        expiry = card.operation_board.expiry
    elif feature in {"deep", "temporal"}:
        expiry = card.archimedea_expiry
        if card.archimedea_activation != start:
            return None
    else:
        expiry = card.rotation_expiry
    if expiry != end:
        return None
    if feature == "weekly_report" and card.render_cache_until != end:
        return None
    # The community shop source deliberately rechecks its verified list
    # every few minutes. Its business expiry is still this weekly boundary;
    # corrections change the actual-data key independently of the source TTL.
    if feature != "acrithis_shop" and card.render_cache_until != end:
        return None
    if not _section_is_complete(card, feature):
        return None

    changes = {"rotation_expiry": end, "render_cache_until": end}
    if feature == "archon":
        changes["operation_board"] = card.operation_board.model_copy(update={"remaining": ""})
    elif feature in {"deep", "temporal"}:
        changes["archimedea_remaining"] = ""
    normalized = card.model_copy(update=changes)
    return PublicWeeklyEdition(
        feature, end, 1800 if feature == "weekly_report" else 1200, normalized
    )


def previewable_partial(card: Card, now: datetime) -> bool:
    """A useful *current public* partial result may be prewarmed in memory only."""
    kind = feature_key(card)
    if (
        not kind
        or card.status != DataStatus.OK
        or card.stale
        or now.tzinfo is None
        or card.fetched_at.tzinfo is None
    ):
        return False
    start, end = week_bounds(now)
    if not start <= card.fetched_at <= now < end:
        return False
    if kind == "archon":
        board = card.operation_board
        return bool(board and board.expiry == end and board.tasks and not _is_missing(board.reward))
    if kind in {"deep", "temporal"}:
        if card.archimedea_activation != start or card.archimedea_expiry != end:
            return False
    elif card.rotation_expiry != end:
        return False
    return any(
        not _is_missing(str(v)) for section in card.sections for row in section.rows for v in row
    )
