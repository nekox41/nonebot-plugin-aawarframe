# 作用：筛选普通、钢铁与九重天裂缝，整理任务列表及剩余时间。
# 编写日期：2026-11-07
# 作者：Aameow

import logging
from dataclasses import dataclass
from datetime import datetime

from ..initialization.nodes import mission_fallback, region_fallback
from ..localization.resolver import node_info, translate
from ..models.common import Card, DataStatus, FissureDisplay, Snapshot
from ..models.worldstate import Fissure, FissureQueryRecord, VoidStorm, VoidStormQueryRecord
from ..rendering.viewmodels import (
    FISSURE_TIERS,
    FissureGroupViewModel,
    FissureMode,
    FissureRowViewModel,
    FissuresCard,
    FissureSingleMode,
    FissuresOverviewViewModel,
    FissuresSingleViewModel,
    fissure_group_view,
    fissure_row_view,
    split_fissure_location,
)
from ..worldstate.parsers.common import ParseError, records
from .cycles import remaining_clock, remaining_time

logger = logging.getLogger(__name__)
TIERS = {key: value[1] for key, value in FISSURE_TIERS.items()}
_TIER_ORDER = {key: index for index, key in enumerate(TIERS)}


@dataclass
class _PreparedGroup:
    group: FissureGroupViewModel
    legacy_items: list[FissureDisplay]
    transitions: list[datetime]
    notes: list[str]


def build_fissures(snapshot: Snapshot, now: datetime, *, hard: bool = False) -> FissuresCard:
    """Original single-mode entry: keep its explicit mode and Card fields."""
    missions, warnings = records(snapshot.data, "ActiveMissions", Fissure)
    mode: FissureSingleMode = "steel" if hard else "normal"
    group = _prepare_group(
        now, mode, [mission for mission in missions if mission.hard == hard], warnings
    )
    return _single_card(snapshot, group, title="钢铁裂缝" if hard else "裂缝")


def build_void_storms(snapshot: Snapshot, now: datetime) -> FissuresCard:
    """Original single-mode VoidStorms entry for internal/API compatibility."""
    missions, warnings = records(snapshot.data, "VoidStorms", VoidStorm)
    return _single_card(
        snapshot, _prepare_group(now, "railjack", missions, warnings), title="九重天裂缝"
    )


def build_fissures_view(
    snapshot: Snapshot, now: datetime, *, mode: FissureMode = "all"
) -> FissuresCard:
    """Build the selected new query view using one already-fetched snapshot."""
    if mode == "all":
        return build_fissures_overview(snapshot, now)
    if mode == "railjack":
        missions, warnings = records(snapshot.data, "VoidStorms", VoidStormQueryRecord)
        group = _prepare_group(now, mode, missions, warnings)
    elif mode in {"normal", "steel"}:
        missions, warnings = records(snapshot.data, "ActiveMissions", FissureQueryRecord)
        group = _prepare_group(
            now,
            mode,
            [mission for mission in missions if mission.hard == (mode == "steel")],
            warnings,
        )
    else:
        raise ValueError(f"未知裂缝视图：{mode}")
    return _single_card(snapshot, group, title=group.group.title)


def build_fissures_overview(snapshot: Snapshot, now: datetime) -> FissuresCard:
    """Classify ActiveMissions once and read VoidStorms from the same snapshot."""
    try:
        active, warnings = records(snapshot.data, "ActiveMissions", FissureQueryRecord)
        normal = _prepare_group(now, "normal", [item for item in active if not item.hard], warnings)
        steel = _prepare_group(now, "steel", [item for item in active if item.hard], warnings)
    except ParseError:
        logger.warning("普通与钢铁裂缝数据暂时无法解析", exc_info=True)
        normal = _unavailable("normal")
        steel = _unavailable("steel")
    try:
        storms, warnings = records(snapshot.data, "VoidStorms", VoidStormQueryRecord)
        railjack = _prepare_group(now, "railjack", storms, warnings)
    except ParseError:
        logger.warning("九重天风暴数据暂时无法解析", exc_info=True)
        railjack = _unavailable("railjack")
    groups = [normal, steel, railjack]
    items = [item for prepared in groups for item in prepared.legacy_items]
    transitions = [moment for prepared in groups for moment in prepared.transitions]
    notes = list(dict.fromkeys(note for prepared in groups for note in prepared.notes))
    status = DataStatus.OK
    if not any(prepared.group.available for prepared in groups):
        status = DataStatus.PARSE_ERROR
    elif not items and all(prepared.group.available for prepared in groups):
        status = DataStatus.EMPTY
    return FissuresCard(
        title="虚空裂缝",
        source=snapshot.source,
        fetched_at=snapshot.fetched_at,
        stale=snapshot.stale,
        status=status,
        render_cache_until=min(transitions, default=None),
        fissure_mode="all",
        fissure_items=items,
        item_total=len(items),
        notes=notes,
        fissures_vm=FissuresOverviewViewModel(
            normal=normal.group, steel=steel.group, railjack=railjack.group
        ),
    )


def _unavailable(mode: FissureSingleMode) -> _PreparedGroup:
    group = fissure_group_view(mode, [], available=False)
    return _PreparedGroup(group, [], [], [f"{group.title}暂时无法获取。"])


def _single_card(snapshot: Snapshot, prepared: _PreparedGroup, *, title: str) -> FissuresCard:
    return FissuresCard(
        title=title,
        source=snapshot.source,
        fetched_at=snapshot.fetched_at,
        stale=snapshot.stale,
        status=DataStatus.OK if prepared.legacy_items else DataStatus.EMPTY,
        render_cache_until=min(prepared.transitions, default=None),
        fissure_mode=prepared.group.mode,
        fissure_items=prepared.legacy_items,
        item_total=len(prepared.legacy_items),
        notes=prepared.notes,
        fissures_vm=FissuresSingleViewModel(mode=prepared.group.mode, group=prepared.group),
    )


def _activation(mission: Fissure | VoidStorm) -> datetime | None:
    activation = mission.activation
    if (
        isinstance(mission, (FissureQueryRecord, VoidStormQueryRecord))
        and activation is not None
        and activation >= mission.expiry
    ):
        return None
    return activation


def _display(
    mission: Fissure | VoidStorm, now: datetime
) -> tuple[FissureDisplay, FissureRowViewModel | None]:
    node = node_info(mission.node)
    name = str(node.get("name") or mission.node)
    raw_region = str(node.get("systemName") or "")
    if not raw_region or raw_region == "未知星球":
        raw_region = mission.region_name or "未知星球"
    planet = region_fallback(raw_region)
    if not node.get("systemName") and mission.node_name:
        name = mission.node_name
    mission_type = mission.mission_type or str(node.get("missionType") or "")
    mission_name = mission_fallback(str(node.get("missionName") or ""))
    if mission_type and mission_type != "MT_RAILJACK":
        localized = translate(mission_type)
        if localized != mission_type:
            mission_name = localized
    if not mission_name or mission_name.startswith("MT_"):
        mission_name = "未知任务"
    faction = str(mission.faction or node.get("faction") or "未知派系")
    faction_name = translate(faction)
    if faction_name.startswith("FC_"):
        faction_name = (
            str(node.get("factionName"))
            if node.get("faction") == faction and node.get("factionName")
            else "Tau"
            if faction == "FC_TAU"
            else "未知派系"
        )
    legacy = FissureDisplay(
        tier=TIERS.get(mission.modifier, mission.modifier),
        tier_key=mission.modifier if mission.modifier in TIERS else "unknown",
        node=name,
        planet=planet,
        mission=mission_name,
        faction=faction_name,
        remaining=remaining_time(mission.expiry, now),
        remaining_short=remaining_clock(mission.expiry, now),
        expiry=mission.expiry,
        urgent=(mission.expiry - now).total_seconds() <= 300,
    )
    view = fissure_row_view(
        legacy, now, activation=_activation(mission), mission_type=mission_type, faction=faction
    )
    return legacy, view


def _prepare_group(
    now: datetime,
    mode: FissureSingleMode,
    missions: list[Fissure] | list[VoidStorm],
    warnings: list[str],
) -> _PreparedGroup:
    transitions = [
        moment
        for mission in missions
        for moment in (_activation(mission), mission.expiry)
        if moment is not None and moment > now
    ]
    pairs = []
    for mission in missions:
        activation = _activation(mission)
        if mission.expiry <= now or (activation is not None and activation > now):
            continue
        pairs.append(_display(mission, now))

    def sort_key(pair: tuple[FissureDisplay, FissureRowViewModel | None]) -> tuple:
        item, view = pair
        region, node_name = (
            (view.region, view.node_name)
            if view
            else split_fissure_location(item.node, item.planet)
        )
        return (
            _TIER_ORDER.get(item.tier_key, len(TIERS)),
            item.expiry,
            region,
            node_name,
            item.mission,
        )

    pairs.sort(key=sort_key)
    legacy_items = [item for item, _ in pairs]
    views = [view for _, view in pairs if view is not None]
    # Keep legacy unknown-tier rows (old API/text), but never fabricate a tier
    # key for the six-tier rendering contract.
    notes = ["部分任务暂时无法显示。"] if warnings or len(views) < len(legacy_items) else []
    return _PreparedGroup(fissure_group_view(mode, views), legacy_items, transitions, notes)


def filter_fissure_card(card: Card, rule: dict) -> Card:
    """Filter actual active tasks without mutating the original query result."""
    from ..subscriptions.rules import fissure_matches

    filters = [rule[key] for key in ("tier", "mission", "planet") if rule.get(key)]
    if not filters:
        return card
    matches = [
        fissure_matches(rule, item.tier, item.mission, item.planet, card.fissure_mode)
        for item in card.fissure_items
    ]
    items = [item for item, match in zip(card.fissure_items, matches) if match]
    updates = {"fissure_items": items, "fissure_filters": filters, "item_total": len(items)}
    if isinstance(card, FissuresCard) and isinstance(card.fissures_vm, FissuresSingleViewModel):
        vm = card.fissures_vm
        # Known rows appear in the same order in the legacy fields and VM.
        known_matches = [
            match for item, match in zip(card.fissure_items, matches) if item.tier_key in TIERS
        ]
        rows = [row for row, match in zip(vm.group.items, known_matches) if match]
        updates["fissures_vm"] = vm.model_copy(
            update={"group": vm.group.model_copy(update={"items": rows, "count": len(rows)})}
        )
    if not items and card.status == DataStatus.OK:
        updates["status"] = DataStatus.EMPTY
    return card.model_copy(update=updates)
