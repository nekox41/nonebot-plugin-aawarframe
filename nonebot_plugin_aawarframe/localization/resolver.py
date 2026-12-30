# 作用：兼容现有调用，明确选择 GRQ 域读取资料和翻译。
# 编写日期：2026-11-13
# 作者：Aameow

import re

from ..grq import get_grq
from ..grq.normalizer import normalize_name as normalize  # noqa: F401
from ..initialization.nodes import (
    faction_fallback,
    merge_tau_node,
    mission_fallback,
    region_fallback,
    wfcd_tau_node,
)
from .resources import ASSETS  # noqa: F401


def load_mapping(filename: str) -> dict:
    return get_grq().mapping(filename)


def translate(value: str) -> str:
    grq = get_grq()
    for domain in ("Desc",):
        resource = grq.get(domain, value)
        if resource:
            return faction_fallback(mission_fallback(region_fallback(resource.name())))
    translated = grq.translate("Desc", value)
    return (
        faction_fallback(mission_fallback(region_fallback(translated)))
        if isinstance(translated, str)
        else translated
    )


def node_info(value: str) -> dict:
    grq = get_grq()
    resource = grq.get("Node", value)
    if not resource:
        grq.translate("Node", value)
    # A newly released location can exist in WorldState before the localized
    # directory knows its name. Keep its identifying number, but do not present
    # a technical key (TauNode155) as if that were a real, translated location.
    name = region_fallback(resource.name() if resource else value)
    if name == value and (identifier := re.fullmatch(r"TauNode([0-9]+)", value)):
        name = f"节点名称暂缺（Tau {identifier[1]}）"
    result = {**(resource.metadata if resource else {}), "name": name}
    # Older node archives/overrides may still lack Tau entries, while the
    # packaged WFCD Items index already contains the exact node and languages.
    if re.fullmatch(r"TauNode[0-9]+", value) and (
        not resource
        or result.get("systemName") in {None, "", "未知星球"}
        or result.get("faction") in {None, "", "未知派系"}
        or result.get("factionName") in {None, "", "无派系", "未知派系"}
        or name == value
        or name.startswith("节点名称暂缺（Tau ")
    ):
        item = grq.get("Items", value)
        if item:
            raw = item.metadata
            localized = raw.get("i18n", {}).get("zh-hans", {})
            node = wfcd_tau_node(raw, {**localized, "name": item.names.get("zh-hans")})
            result = merge_tau_node(result, node, value)
    name = result["name"]
    if region := result.get("systemName"):
        result["systemName"] = region_fallback(region)
    elif name in {"熔城", "佩里塔"}:
        result["systemName"] = name
    if mission := result.get("missionName"):
        result["missionName"] = mission_fallback(mission)
    elif mission_type := result.get("missionType"):
        result["missionName"] = mission_fallback(mission_type)
    if faction := result.get("factionName"):
        result["factionName"] = faction_fallback(faction)
    return result


class ItemResolver:
    def __init__(self, items: list):
        self.grq = get_grq()
        self.grq.sync_market(items)
        self.allowed = {
            resource.id
            for item in items
            if item.tradable
            if (resource := self.grq.market_product(item.slug))
        }

    def resolve_result(self, value):
        # 中文名称后的 p 表示 Prime；保留英文原名和自定义别名的精确匹配。
        original = self.grq.search_market(value, self.allowed)
        if original.exact:
            return original
        if re.search(r"(?:[\u4e00-\u9fff]|\s)[pP]$", value.strip()):
            expanded = value.strip()[:-1].rstrip() + " Prime"
            return self.grq.search_market(expanded, self.allowed)
        return original

    def resolve(self, value):
        result = self.resolve_result(value)
        return result.resource.identifiers.get("market.slug") if result.resource else None
