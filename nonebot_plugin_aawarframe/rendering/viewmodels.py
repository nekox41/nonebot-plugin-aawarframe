# Desc: 实现 rendering 层的 viewmodels 功能。
# Date: 2026-11-15
# Author: Aameow

import re
from datetime import datetime
from math import ceil
from typing import Literal

from pydantic import BaseModel, Field, computed_field

from ..initialization.nodes import region_fallback
from ..models.common import Card, FissureDisplay, Section
from ..models.wiki import WikiSearchResult

FissureMode = Literal["all", "normal", "steel", "railjack"]
FissureSingleMode = Literal["normal", "steel", "railjack"]
FissureTierKey = Literal["lith", "meso", "neo", "axi", "requiem", "omnia"]
FissureUrgency = Literal["normal", "warn", "urgent"]

FISSURE_TIERS: dict[str, tuple[FissureTierKey, str]] = {
    "VoidT1": ("lith", "古纪"),
    "VoidT2": ("meso", "前纪"),
    "VoidT3": ("neo", "中纪"),
    "VoidT4": ("axi", "后纪"),
    "VoidT5": ("requiem", "安魂"),
    "VoidT6": ("omnia", "全能"),
}
FISSURE_GROUPS: dict[FissureSingleMode, tuple[str, str]] = {
    "normal": ("普通裂缝", "常规星图"),
    "steel": ("钢铁裂缝", "钢铁之路"),
    "railjack": ("九重天风暴", "虚空风暴"),
}

_MISSION_ICONS = {
    "MT_CAPTURE": "capture",
    "捕获": "capture",
    "capture": "capture",
    "MT_EXTERMINATION": "exterminate",
    "歼灭": "exterminate",
    "exterminate": "exterminate",
    "MT_SURVIVAL": "survival",
    "生存": "survival",
    "survival": "survival",
    "MT_ARTIFACT": "disruption",
    "MT_DISRUPTION": "disruption",
    "中断": "disruption",
    "disruption": "disruption",
    "MT_VOID_CASCADE": "cascade",
    "虚空覆涌": "cascade",
    "虚空瀑流": "cascade",
    "cascade": "cascade",
    "MT_DEFENSE": "defense",
    "防御": "defense",
    "defense": "defense",
    "MT_MOBILE_DEFENSE": "mobile_defense",
    "移动防御": "mobile_defense",
    "mobile defense": "mobile_defense",
    "MT_RESCUE": "rescue",
    "救援": "rescue",
    "rescue": "rescue",
    "MT_SABOTAGE": "sabotage",
    "破坏": "sabotage",
    "sabotage": "sabotage",
    "MT_INTEL": "spy",
    "MT_SPY": "spy",
    "间谍": "spy",
    "spy": "spy",
    "MT_EXCAVATE": "excavation",
    "挖掘": "excavation",
    "excavation": "excavation",
    "MT_TERRITORY": "interception",
    "拦截": "interception",
    "interception": "interception",
    "MT_EVACUATION": "defection",
    "叛逃": "defection",
    "defection": "defection",
    "MT_ALCHEMY": "alchemy",
    "炼金": "alchemy",
    "元素转换": "alchemy",
    "alchemy": "alchemy",
    "MT_MIRROR_DEFENSE": "mirror_defense",
    "镜像防御": "mirror_defense",
    "mirror defense": "mirror_defense",
    "MT_SKIRMISH": "skirmish",
    "前哨战": "skirmish",
    "skirmish": "skirmish",
    "MT_VOLATILE": "volatile",
    "挥发": "volatile",
    "爆破": "volatile",
    "volatile": "volatile",
    "MT_ORPHIX": "orphi",
    "奥菲斯": "orphi",
    "orphix": "orphi",
}
_FACTION_KEYS = {
    "FC_GRINEER": "grineer",
    "Grineer": "grineer",
    "克隆尼": "grineer",
    "FC_CORPUS": "corpus",
    "Corpus": "corpus",
    "科普斯": "corpus",
    "FC_INFESTATION": "infested",
    "Infested": "infested",
    "感染者": "infested",
    "FC_CORRUPTED": "corrupted",
    "FC_OROKIN": "corrupted",
    "堕落者": "corrupted",
    "Corrupted": "corrupted",
    "FC_MITW": "murmur",
    "低语者": "murmur",
    "Murmur": "murmur",
    "FC_SENTIENT": "sentient",
    "Sentient": "sentient",
    "FC_TAU": "tau",
    "FC_TAU_SENTIENT": "tau",
    "FC_DAZANNAH": "tau",
    "熔城溺亡帮": "tau",
    "污沼派达扎纳": "tau",
    "Tau": "tau",
}


class FissureRowViewModel(BaseModel):
    tier_key: FissureTierKey
    tier_label: str
    mission_type: str
    mission_icon_key: str
    region: str
    node_name: str
    faction: str
    faction_key: str
    remaining_text: str
    progress_pct: int = Field(ge=0, le=100)
    urgency: FissureUrgency
    is_tau: bool


class FissureGroupViewModel(BaseModel):
    mode: FissureSingleMode
    title: str
    badge: str
    count: int = Field(ge=0)
    items: list[FissureRowViewModel]
    available: bool = True


class FissuresOverviewViewModel(BaseModel):
    mode: Literal["all"] = "all"
    normal: FissureGroupViewModel
    steel: FissureGroupViewModel
    railjack: FissureGroupViewModel

    @computed_field
    @property
    def groups(self) -> list[FissureGroupViewModel]:
        return [self.normal, self.steel, self.railjack]


class FissuresSingleViewModel(BaseModel):
    mode: FissureSingleMode
    group: FissureGroupViewModel


class FissuresCard(Card):
    """Keep the legacy Card fields for API callers; the VM is the visual contract."""

    fissures_vm: FissuresOverviewViewModel | FissuresSingleViewModel

    def text(self) -> str:
        if isinstance(self.fissures_vm, FissuresSingleViewModel):
            return super().text()
        sections = [
            Section(
                title=group.title,
                rows=[
                    [
                        row.tier_label,
                        row.mission_type,
                        " / ".join(filter(None, (row.node_name, row.region))),
                        row.faction,
                        "剩余 " + row.remaining_text,
                    ]
                    for row in group.items
                ],
                notes=(
                    []
                    if group.items
                    else ["当前暂无任务。" if group.available else "任务暂时无法获取。"]
                ),
            )
            for group in self.fissures_vm.groups
        ]
        return Card.text(
            self.model_copy(update={"fissure_mode": "", "fissure_items": [], "sections": sections})
        )


def split_fissure_location(node: str, region: str) -> tuple[str, str]:
    """Keep the region and the independent node, removing only redundant parentheses."""
    region = region_fallback(region.strip()) or "未知星球"
    node = region_fallback(node.strip())
    match = re.fullmatch(r"(.*?)\s*[(（]\s*([^()（）]+?)\s*[)）]", node)
    if match:
        before, inside = (region_fallback(part.strip()) for part in match.groups())
        if inside.casefold() == region.casefold():
            node = before
        elif before.casefold() == region.casefold():
            node = inside
        elif region == "未知星球" and inside in {"熔城", "佩里塔"}:
            region, node = inside, before
    if region == "未知星球" and node in {"熔城", "佩里塔"}:
        region = node
    if node.casefold() == region.casefold():
        node = ""
    return region, node


def fissure_row_view(
    item: FissureDisplay,
    now: datetime,
    *,
    activation: datetime | None = None,
    mission_type: str = "",
    faction: str = "",
) -> FissureRowViewModel | None:
    tier = FISSURE_TIERS.get(item.tier_key)
    if tier is None:
        # Future tiers cannot be mapped to one of the six known tier keys.
        return None
    region, node_name = split_fissure_location(item.node, item.planet)
    seconds = max(0.0, (item.expiry - now).total_seconds())
    duration = (item.expiry - activation).total_seconds() if activation is not None else 0
    progress = (
        max(0, min(100, round(seconds / duration * 100)))
        if duration > 0
        else max(4, min(100, round(seconds / 5400 * 100)))
    )
    minutes = ceil(seconds / 60)
    hours, rest = divmod(minutes, 60)
    remaining_text = (
        "即将结束"
        if seconds < 60
        else (f"{hours}h {rest}m" if rest else f"{hours}h")
        if hours
        else f"{minutes}m"
    )
    urgency: FissureUrgency = "urgent" if seconds < 600 else "warn" if seconds <= 1200 else "normal"
    is_tau = tier[0] == "omnia" and region in {"熔城", "佩里塔"}
    return FissureRowViewModel(
        tier_key=tier[0],
        tier_label=tier[1],
        mission_type=item.mission,
        mission_icon_key=_MISSION_ICONS.get(
            mission_type, _MISSION_ICONS.get(item.mission, "default")
        ),
        region=region,
        node_name=node_name,
        faction=item.faction,
        faction_key="tau"
        if is_tau
        else _FACTION_KEYS.get(faction, _FACTION_KEYS.get(item.faction, "default")),
        remaining_text=remaining_text,
        progress_pct=progress,
        urgency=urgency,
        is_tau=is_tau,
    )


def fissure_group_view(
    mode: FissureSingleMode,
    items: list[FissureRowViewModel],
    *,
    available: bool = True,
) -> FissureGroupViewModel:
    title, badge = FISSURE_GROUPS[mode]
    return FissureGroupViewModel(
        mode=mode, title=title, badge=badge, count=len(items), items=items, available=available
    )


def fissures_viewmodel_from_card(card: Card) -> FissuresOverviewViewModel | FissuresSingleViewModel:
    """Compatibility bridge for older caller-created single-mode Card instances."""
    if isinstance(card, FissuresCard):
        return card.fissures_vm
    mode = card.fissure_mode
    if mode not in FISSURE_GROUPS:
        raise ValueError("旧裂缝卡片缺少有效单模式")
    rows = [
        row
        for item in card.fissure_items
        if (row := fissure_row_view(item, card.fetched_at)) is not None
    ]
    return FissuresSingleViewModel(mode=mode, group=fissure_group_view(mode, rows))


def paginate(card: Card, *, max_rows: int = 12, max_characters: int = 1000) -> list[Card]:
    if card.parts_board:
        pages, parts, cost = [], [], 0

        def flush():
            page = card.model_copy(
                update={"parts_board": card.parts_board.model_copy(update={"parts": list(parts)})}
            )
            pages.append(page)

        for part in card.parts_board.parts:
            chunks = [part.relics[i : i + 48] for i in range(0, len(part.relics), 48)] or [[]]
            for chunk in chunks:
                size = len(chunk) + 6
                if parts and cost + size > 64:
                    flush()
                    parts, cost = [], 0
                parts.append(part.model_copy(update={"relics": chunk}))
                cost += size
        if parts:
            flush()
        return pages or [card]
    if card.relic_board:
        return [card]
    if (
        card.trend_board
        or card.attribute_rows
        or card.command_names
        or card.riven_market_board
        or card.riven_values_board
    ):
        return [card]
    if card.trader_board:
        return [card]
    if card.operation_board:
        items = card.operation_board.invasions
        if len(items) <= 20:
            return [card.model_copy(deep=True)]
        pages = []
        for start in range(0, len(items), 20):
            page = card.model_copy(deep=True)
            page.operation_board.invasions = page.operation_board.invasions[start : start + 20]
            pages.append(page)
        return pages
    if (
        card.arbitration_board
        or card.market_board
        or card.fissure_mode
        or card.bounty_mode
        or card.archimedea_mode
        or card.nightwave_mode
        or card.weekly_mode
    ):
        # 专用卡片使用紧凑排版，在一张自适应高度的图片中保留所有任务。
        return [card.model_copy(deep=True)]
    pages = []
    current = card.model_copy(update={"sections": []}, deep=True)
    count = size = 0
    for section in card.sections:
        if not section.rows:
            if count >= max_rows:
                pages.append(current)
                current = card.model_copy(update={"sections": []}, deep=True)
                count = size = 0
            current.sections.append(section.model_copy(deep=True))
            count += 1
            continue
        chunk = Section(title=section.title, columns=section.columns, notes=section.notes)
        for row in section.rows:
            row_size = sum(len(cell) for cell in row)
            if count and (count >= max_rows or size + row_size > max_characters):
                if chunk.rows:
                    current.sections.append(chunk)
                pages.append(current)
                current = card.model_copy(update={"sections": []}, deep=True)
                chunk = Section(title=section.title, columns=section.columns, notes=section.notes)
                count = size = 0
            chunk.rows.append(row)
            count += 1
            size += row_size
        if chunk.rows:
            current.sections.append(chunk)
    if current.sections or not pages:
        pages.append(current)
    return pages


def fallback_text(card: Card, limit: int = 1800) -> str:
    text = card.text()
    if len(text) <= limit:
        return text
    # Preserve the actual stale state and timestamp if the result is truncated.
    body, suffix = text, ""
    if card.stale:
        body, status, source, timestamp = text.rsplit("\n", 3)
        suffix = "\n".join([status, source, timestamp])
    notice = "内容较长，仅显示部分结果。"
    budget = max(0, limit - len(notice) - len(suffix) - 2)
    excerpt = body[:budget]
    if "\n" in excerpt:
        excerpt = excerpt.rsplit("\n", 1)[0]
    return "\n".join(filter(None, [excerpt, notice, suffix]))[:limit]


def wiki_text(result: WikiSearchResult) -> str:
    if not result.entries:
        return f"未找到与“{result.query}”相关的 Wiki 条目。"
    return "\n\n".join(
        f"{entry.title}\n{entry.description}\n{entry.url}" for entry in result.entries
    )
