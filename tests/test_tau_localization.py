"""Tau node/faction regressions from WFCD and the live 2026-12-30 WorldState."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from nonebot_plugin_aawarframe.grq.models import Resource
from nonebot_plugin_aawarframe.initialization.nodes import (
    faction_fallback,
    merge_tau_node,
    prepare_nodes,
    supplement_tau_descriptions,
    wfcd_tau_node,
)
from nonebot_plugin_aawarframe.localization import resolver
from nonebot_plugin_aawarframe.localization.resources import raw_mapping
from nonebot_plugin_aawarframe.models.common import Snapshot
from nonebot_plugin_aawarframe.rendering.renderer import CardRenderer
from nonebot_plugin_aawarframe.services.fissures import build_fissures_overview, build_fissures_view
from nonebot_plugin_aawarframe.subscriptions.sources import fissure_events

# Stable IDs, English names and indices from WFCD/warframe-items Node.json,
# names from the same revision's i18n/zh.json. Keep tests fully offline.
ROWS = [
    (102, "Assassination", "刺杀", "Fornax", 0, 11),
    (104, "Void Cascade", "虚空覆涌", "Fornax", 35, 11),
    (112, "Mayhem", "作乱", "Fornax", 49, 11),
    (120, "Racket", "黑产", "Fornax", 47, 11),
    (122, "Spy", "间谍", "Fornax", 7, 11),
    (124, "Survival", "生存", "Fornax", 2, 11),
    (151, "Olivine", "橄榄石", "Perita", 1, 10),
    (152, "Ooid", "卵石", "Perita", 2, 10),
    (153, "Garnet", "石榴石", "Perita", 0, 10),
    (154, "Silica", "硅石", "Perita", 9, 10),
    (155, "Coral", "珊瑚石", "Perita", 8, 10),
    (156, "Basalt", "玄武岩", "Perita", 48, 10),
]


def fixture_node(entry):
    number, name, zh_name, region, mission, faction = entry
    key = f"TauNode{number}"
    localized = {"name": zh_name, "systemName": "熔城" if region == "Fornax" else "佩里塔"}
    raw = {
        "uniqueName": key,
        "name": name,
        "systemName": region,
        "missionIndex": mission,
        "factionIndex": faction,
        "i18n": {"zh-hans": {"systemName": localized["systemName"]}},
    }
    return key, raw, localized


@pytest.mark.parametrize("entry", ROWS)
def test_wfcd_tau_exact_node_and_faction(entry):
    _, raw, zh = fixture_node(entry)
    result = wfcd_tau_node(raw, zh)
    assert result["name"] == zh["name"]
    assert result["systemName"] == zh["systemName"]
    expected = (
        ("FC_TAU_SENTIENT", "熔城溺亡帮")
        if entry[3] == "Fornax"
        else ("FC_DAZANNAH", "污沼派达扎纳")
    )
    assert (result["faction"], result["factionName"]) == expected
    # The old export's faction 10 = Duviri, 11 = Tenno must not be used.
    assert "faction" not in wfcd_tau_node({**raw, "factionIndex": 99}, zh)


def test_build_merge_preserves_old_map_and_does_not_guess_unknown_id():
    mapped = {key: wfcd_tau_node(raw, zh) for key, raw, zh in map(fixture_node, ROWS)}
    existing = {
        "SolNode1": {"name": "旧节点", "systemName": "地球"},
        "TauNode155": {"name": "TauNode155"},
    }
    descriptions = {"mission_types": {}, "factions": {"FC_SENTIENT": "Sentient"}}
    supplement_tau_descriptions(descriptions)
    nodes = prepare_nodes(existing, {}, [(3600, "SolNode1")], descriptions, wfcd_nodes=mapped)
    assert len(nodes) == 13
    assert nodes["SolNode1"]["name"] == "旧节点"
    assert nodes["SolNode1"]["arbitration"]["grade"] == "F"
    assert nodes["SolNode1"]["arbitration"]["vitus_per_hour"] is None
    assert nodes["TauNode155"]["name"] == "珊瑚石"
    assert nodes["TauNode155"]["factionName"] == "污沼派达扎纳"
    assert nodes["TauNode156"]["missionType"] == "MT_CONVOY_DEFENSE"
    assert nodes["TauNode156"]["missionName"] == "车队"
    assert nodes["TauNode124"]["arbitration"] is None
    assert nodes["TauNode112"]["missionType"] is None
    assert nodes["TauNode112"]["missionName"] == "作乱"
    assert "TauNode99999" not in nodes
    assert (
        merge_tau_node({"name": "用户自定义"}, mapped["TauNode155"], "TauNode155")["name"]
        == "用户自定义"
    )
    assert not wfcd_tau_node({"uniqueName": "TauNode99999", "systemName": "Unknown"}, {})
    assert faction_fallback("FC_UNKNOWN") == "FC_UNKNOWN"
    conflict = merge_tau_node({"faction": "FC_CORRUPTED"}, mapped["TauNode155"], "TauNode155")
    assert conflict["faction"] == "FC_CORRUPTED" and "factionName" not in conflict


def test_packaged_resources_include_tau_star_chart():
    # CI builds and installs the offline resource package before pytest.
    nodes = raw_mapping("ExportRegions_zh.json")
    desc = raw_mapping("descriptions.json")
    for key, _, zh in map(fixture_node, ROWS):
        assert nodes[key]["name"] == zh["name"]
        assert nodes[key]["systemName"] == zh["systemName"]
        assert nodes[key]["factionName"] in {"熔城溺亡帮", "污沼派达扎纳"}
    assert desc["factions"]["FC_TAU_SENTIENT"] == "熔城溺亡帮"
    assert desc["factions"]["FC_DAZANNAH"] == "污沼派达扎纳"


def test_missing_node_map_uses_local_wfcd_items_and_live_fissures(monkeypatch):
    items = {
        key: Resource(id=key, names={"en": raw["name"], "zh-hans": zh["name"]}, metadata=raw)
        for key, raw, zh in map(fixture_node, ROWS)
    }
    grq = SimpleNamespace(
        get=lambda domain, key: items.get(key) if domain == "Items" else None,
        translate=lambda domain, key: {"MT_DEFENSE": "防御", "MT_SURVIVAL": "生存"}.get(key, key),
    )
    monkeypatch.setattr(resolver, "get_grq", lambda: grq)
    now = datetime(2026, 12, 30, tzinfo=timezone.utc)
    # Reproduce actual WorldState shape: faction omitted, MissionType explicit.
    live = [
        (156, "MT_CONVOY_DEFENSE", False),
        (155, "MT_DEFENSE", True),
        (124, "MT_SURVIVAL", False),
        (124, "MT_SURVIVAL", True),
    ]
    data = {
        "ActiveMissions": [
            {
                "Node": f"TauNode{node}",
                "Modifier": "VoidT6",
                "MissionType": mission,
                "Hard": hard,
                "Activation": now.isoformat(),
                "Expiry": (now + timedelta(minutes=30)).isoformat(),
            }
            for node, mission, hard in live
        ],
        "VoidStorms": [],
    }
    card = build_fissures_overview(Snapshot(source="recorded", data=data), now)
    rows = [row for group in card.fissures_vm.groups for row in group.items]
    assert len(rows) == 4
    assert {row.node_name for row in rows} == {"玄武岩", "珊瑚石", "生存"}
    assert {row.region for row in rows} == {"熔城", "佩里塔"}
    assert all(row.is_tau and row.faction_key == "tau" for row in rows)
    coral = next(row for row in rows if row.node_name == "珊瑚石")
    assert (coral.region, coral.mission_type, coral.faction) == ("佩里塔", "防御", "污沼派达扎纳")
    assert next(row for row in rows if row.node_name == "玄武岩").mission_type == "车队"
    assert resolver.translate("FC_TAU_SENTIENT") == "熔城溺亡帮"
    assert resolver.node_info("TauNode99999")["name"] == "节点名称暂缺（Tau 99999）"
    for mode in ("all", "normal", "steel"):
        view = build_fissures_view(Snapshot(source="recorded", data=data), now, mode=mode)
        for theme in ("lacuna", "relay", "slice"):
            html = CardRenderer().html(view, theme=theme)
            assert "未知派系" not in html and "未知星球" not in html and "节点名称暂缺" not in html
    events, _ = fissure_events(data, now, {"mode": "steel", "planet": "佩里塔"})
    assert len(events) == 1 and "珊瑚石" in events[0].detail
