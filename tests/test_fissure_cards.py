# 作用：验证裂缝分类、分页及任务卡片的安全展示。
# 编写日期：2026-11-07
# 作者：Aameow

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from nonebot_plugin_aawarframe.models.common import Snapshot
from nonebot_plugin_aawarframe.rendering.renderer import CardRenderer
from nonebot_plugin_aawarframe.rendering.viewmodels import paginate
from nonebot_plugin_aawarframe.services.fissures import (
    build_fissures,
    build_fissures_overview,
    build_fissures_view,
)
from nonebot_plugin_aawarframe.services.worldstate import WorldStateService

NOW = datetime(2026, 11, 7, tzinfo=timezone.utc)


def mission(index, *, hard=False, seconds=600):
    return {
        "Node": f"UnknownNode{index}",
        "Modifier": f"VoidT{index % 6 + 1}",
        "Hard": hard,
        "Activation": NOW.isoformat(),
        "Expiry": (NOW + timedelta(seconds=seconds)).isoformat(),
    }


def test_normal_and_steel_are_separate_and_expired_tasks_are_hidden():
    snapshot = Snapshot(
        source="fixture",
        data={
            "ActiveMissions": [
                mission(0),
                mission(1, hard=True, seconds=300),
                mission(2, seconds=0),
                {**mission(3), "Activation": (NOW + timedelta(seconds=1)).isoformat()},
            ]
        },
    )
    normal = build_fissures(snapshot, NOW)
    steel = build_fissures(snapshot, NOW, hard=True)
    assert [item.node for item in normal.fissure_items] == ["UnknownNode0"]
    assert steel.fissure_items[0].urgent
    assert steel.fissure_mode == "steel" and normal.fissure_mode == "normal"


@pytest.mark.parametrize("count", [12, 24, 36])
def test_single_image_preserves_all_tasks_and_totals(count):
    snapshot = Snapshot(
        source="fixture", data={"ActiveMissions": [mission(i) for i in range(count)]}
    )
    card = build_fissures(snapshot, NOW)
    pages = paginate(card)
    assert [len(page.fissure_items) for page in pages] == [count]
    assert all(page.item_total == count for page in pages)
    assert [item for page in pages for item in page.fissure_items] == card.fissure_items


def test_empty_and_external_text_are_rendered_safely():
    renderer = CardRenderer()
    card = build_fissures(Snapshot(source="fixture", data={"ActiveMissions": []}), NOW)
    assert "当前暂无活跃任务" in renderer.html(card)
    card = build_fissures(Snapshot(source="fixture", data={"ActiveMissions": [mission(0)]}), NOW)
    card.fissures_vm.group.items[0].node_name = "<script>bad()</script>"
    html = renderer.html(card)
    assert "<script>" not in html and "&lt;script&gt;" in html
    assert "By. Aameow" not in html and "北京时间" not in html


@pytest.mark.parametrize("mode", ["normal", "steel", "railjack"])
def test_single_column_has_requested_tier_order(mode):
    missions = [mission(i, hard=mode == "steel") for i in (5, 3, 2, 0, 1, 4)]
    if mode == "railjack":
        for item in missions:
            item["ActiveMissionTier"] = item.pop("Modifier")
        data = {"VoidStorms": missions}
    else:
        data = {"ActiveMissions": missions}
    card = build_fissures_view(Snapshot(source="fixture", data=data), NOW, mode=mode)
    rows = card.fissures_vm.group.items
    tiers = ["lith", "meso", "neo", "axi", "requiem", "omnia"]
    assert [row.tier_key for row in rows] == tiers
    markup = CardRenderer().html(card)
    assert f'class="card fs-card fs-card--single fs-card--{mode}"' in markup
    positions = [markup.index(f'class="fs-tier fs-tier--{tier}"') for tier in tiers]
    assert positions == sorted(positions)
    assert markup.count('class="fs-row"') == 6
    assert 'class="fs-list fs-list--2col"' not in markup


@pytest.mark.asyncio
@pytest.mark.parametrize("feature", ["fissures", "steel_fissures", "railjack_fissures"])
async def test_dispatch_filters_real_fixture_tasks_and_keeps_no_arg(monkeypatch, feature):
    from nonebot_plugin_aawarframe.commands import router
    from nonebot_plugin_aawarframe.services import fissures

    nodes = {
        "UnknownNode0": {"name": "任务A", "systemName": "地球", "missionName": "捕获"},
        "UnknownNode1": {"name": "任务B", "systemName": "地球", "missionName": "歼灭"},
        "UnknownNode6": {"name": "任务C", "systemName": "火星", "missionName": "捕获"},
    }
    monkeypatch.setattr(fissures, "node_info", lambda node: nodes[node])
    monkeypatch.setattr(fissures, "translate", lambda value: value)
    raw = [mission(i, hard=feature == "steel_fissures") for i in (0, 1, 6)]
    if feature == "railjack_fissures":
        nodes["UnknownNode0"]["systemName"] = "地球比邻星"
        for item in raw:
            item["ActiveMissionTier"] = item.pop("Modifier")
        snapshot = Snapshot(source="fixture", data={"VoidStorms": raw})
        original = fissures.build_void_storms(snapshot, NOW)
    else:
        snapshot = Snapshot(source="fixture", data={"ActiveMissions": raw})
        original = build_fissures(snapshot, NOW, hard=feature == "steel_fissures")
    world = SimpleNamespace(query=AsyncMock(return_value=original))
    runtime = SimpleNamespace(world=world)
    monkeypatch.setattr(router, "get_runtime", lambda: runtime)
    response = AsyncMock(side_effect=lambda card, runtime: card)
    monkeypatch.setattr(router, "response", response)
    filtered = await router.dispatch(feature, "古纪 捕获 地球", legacy_fissure_query=True)
    assert [row.node for row in filtered.fissure_items] == ["任务A"]
    assert filtered.item_total == 1 and filtered.fissure_filters == ["古纪", "捕获", "地球"]
    assert len(original.fissure_items) == 3
    assert (await router.dispatch(feature, legacy_fissure_query=True)) is original
    empty = await router.dispatch(feature, "后纪", legacy_fissure_query=True)
    assert not empty.fissure_items and empty.status == "empty"
    invalid = await router.dispatch(feature, "古纪 后纪", legacy_fissure_query=True)
    assert "用法" in invalid[0].data["text"]


@pytest.mark.parametrize(
    ("arguments", "mode"),
    [("", "all"), (" 普通 ", "normal"), ("STEEL", "steel"), ("风暴", "railjack")],
)
async def test_dispatch_queries_exactly_one_requested_mode(monkeypatch, arguments, mode):
    from nonebot_plugin_aawarframe.commands import router

    data = {"ActiveMissions": [mission(0), mission(1, hard=True)], "VoidStorms": []}
    card = build_fissures_view(Snapshot(source="fixture", data=data), NOW, mode=mode)
    query = AsyncMock(return_value=card)
    monkeypatch.setattr(
        router, "get_runtime", lambda: SimpleNamespace(world=SimpleNamespace(query=query))
    )
    monkeypatch.setattr(router, "response", AsyncMock(side_effect=lambda card, runtime: card))
    assert (await router.dispatch("fissures", arguments)) is card
    query.assert_awaited_once_with("fissures", fissure_mode=mode)
    invalid = await router.dispatch("fissures", "古纪 地球")
    assert all(
        command in invalid.extract_plain_text()
        for command in ("裂缝", "裂缝 普通", "裂缝 钢铁", "裂缝 九重天")
    )
    assert query.await_count == 1


async def test_overview_single_snapshot_and_distinct_source_failure(monkeypatch):
    monkeypatch.setattr("nonebot_plugin_aawarframe.services.worldstate.utcnow", lambda: NOW)
    snapshot = Snapshot(
        source="fixture",
        stale=True,
        data={"ActiveMissions": [mission(0), mission(1, hard=True)], "VoidStorms": None},
    )
    provider = SimpleNamespace(fetch=AsyncMock(return_value=snapshot))
    service = WorldStateService(provider)
    card = await service.query("fissures", fissure_mode="all")
    provider.fetch.assert_awaited_once()
    assert card.fissure_mode == card.fissures_vm.mode == "all"
    assert [(group.mode, group.count, group.available) for group in card.fissures_vm.groups] == [
        ("normal", 1, True),
        ("steel", 1, True),
        ("railjack", 0, False),
    ]
    assert card.stale
    assert "任务暂时无法获取" in CardRenderer().html(card)
    assert all(name in card.text() for name in ("普通裂缝", "钢铁裂缝", "九重天风暴"))
    assert (await service.query("fissures")).fissure_mode == "normal"
    all_empty = build_fissures_overview(
        Snapshot(source="fixture", data={"ActiveMissions": [], "VoidStorms": []}), NOW
    )
    assert all_empty.status == "empty"
    assert CardRenderer().html(all_empty).count('class="fs-empty"') == 3


def test_urgency_progress_and_tau_fallback(monkeypatch):
    from nonebot_plugin_aawarframe.services import fissures

    nodes = {
        "TauNode1": {"name": "Fornax", "systemName": "Fornax", "missionName": "Harvest"},
        "TauNode2": {"name": "Perita (Perita)", "systemName": "Perita", "missionName": "Convoy"},
        "UnknownNode0": {"name": "Ares (火星)", "systemName": "火星", "missionName": "生存"},
        "UnknownNode6": {"name": "Zed", "systemName": "火星", "missionName": "捕获"},
        "UnknownNode12": {"name": "Alpha", "systemName": "火星", "missionName": "捕获"},
    }
    monkeypatch.setattr(fissures, "node_info", lambda node: nodes[node])
    monkeypatch.setattr(fissures, "translate", str)
    rows = [
        {**mission(5, seconds=59), "Node": "TauNode1"},
        {**mission(5, seconds=600), "Node": "TauNode2"},
        {**mission(0, seconds=1200), "Activation": (NOW - timedelta(seconds=1200)).isoformat()},
        mission(6, seconds=1201),
        mission(12, seconds=1201),
    ]
    del rows[3]["Activation"]
    view = build_fissures_view(
        Snapshot(source="fixture", data={"ActiveMissions": rows}), NOW, mode="normal"
    ).fissures_vm.group.items
    assert [row.node_name for row in view[:3]] == ["Ares", "Alpha", "Zed"]
    assert [row.urgency for row in view] == ["warn", "normal", "normal", "urgent", "warn"]
    assert view[0].progress_pct == 50 and view[2].progress_pct == 22
    assert [row.region for row in view[-2:]] == ["熔城", "佩里塔"]
    assert all(row.is_tau and row.faction_key == "tau" and not row.node_name for row in view[-2:])
    assert [row.remaining_text for row in view[-2:]] == ["即将结束", "10m"]


def test_unknown_tier_not_fabricated_and_old_card_retained():
    snapshot = Snapshot(
        source="fixture",
        data={"ActiveMissions": [{**mission(0), "Modifier": "FutureTier"}], "VoidStorms": []},
    )
    legacy = build_fissures(snapshot, NOW)
    overview = build_fissures_overview(snapshot, NOW)
    assert legacy.fissure_items[0].tier == "FutureTier"
    assert not overview.fissures_vm.normal.items and overview.notes
    assert "部分任务暂时无法显示" in CardRenderer().html(overview)
