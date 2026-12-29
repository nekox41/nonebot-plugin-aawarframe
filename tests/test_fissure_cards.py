# 作用：验证裂缝分类、分页及任务卡片的安全展示。
# 编写日期：2026-11-07
# 作者：Aameow

from datetime import datetime, timedelta, timezone

import pytest

from nonebot_plugin_aawarframe.models.common import Snapshot
from nonebot_plugin_aawarframe.rendering.renderer import CardRenderer
from nonebot_plugin_aawarframe.rendering.viewmodels import paginate
from nonebot_plugin_aawarframe.services.fissures import build_fissures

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
    assert "当前暂无任务" in renderer.html(card)
    card = build_fissures(Snapshot(source="fixture", data={"ActiveMissions": [mission(0)]}), NOW)
    card.fissure_items[0].node = "<script>bad()</script>"
    html = renderer.html(card)
    assert "<script>" not in html and "&lt;script&gt;" in html
    assert "By. Aameow" not in html and "北京时间" not in html


@pytest.mark.parametrize("hard", [False, True])
def test_two_columns_have_requested_tier_order(hard):
    from html.parser import HTMLParser

    class Groups(HTMLParser):
        def __init__(self):
            super().__init__()
            self.side = None
            self.tiers = {"left": [], "right": []}

        def handle_starttag(self, tag, attrs):
            values = dict(attrs)
            if "data-column" in values:
                self.side = values["data-column"]
            if "data-tier" in values and self.side in self.tiers:
                self.tiers[self.side].append(values["data-tier"])

    card = build_fissures(
        Snapshot(
            source="fixture", data={"ActiveMissions": [mission(i, hard=hard) for i in range(6)]}
        ),
        NOW,
        hard=hard,
    )
    parser = Groups()
    parser.feed(CardRenderer().html(card))
    assert parser.tiers == {
        "left": ["VoidT1", "VoidT2", "VoidT3"],
        "right": ["VoidT4", "VoidT6", "VoidT5"],
    }


def test_railjack_has_lith_meso_left_and_neo_axi_right():
    from nonebot_plugin_aawarframe.services.fissures import build_void_storms

    storms = []
    for i in range(4):
        raw = mission(i)
        raw["ActiveMissionTier"] = raw.pop("Modifier")
        storms.append(raw)
    card = build_void_storms(Snapshot(source="fixture", data={"VoidStorms": storms}), NOW)
    html = CardRenderer().html(card)
    left, right = html.split('data-column="right"', 1)
    assert "古纪" in left and "前纪" in left
    assert "中纪" not in left and "后纪" not in left
    assert right.index("中纪") < right.index("后纪")
    assert "UnknownNode0" in html


@pytest.mark.asyncio
@pytest.mark.parametrize("feature", ["fissures", "steel_fissures", "railjack_fissures"])
async def test_dispatch_filters_real_fixture_tasks_and_keeps_no_arg(monkeypatch, feature):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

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
    filtered = await router.dispatch(feature, "古纪 捕获 地球")
    assert [row.node for row in filtered.fissure_items] == ["任务A"]
    assert filtered.item_total == 1 and filtered.fissure_filters == ["古纪", "捕获", "地球"]
    assert len(original.fissure_items) == 3
    assert (await router.dispatch(feature)) is original
    empty = await router.dispatch(feature, "后纪")
    assert not empty.fissure_items and empty.status == "empty"
    invalid = await router.dispatch(feature, "古纪 后纪")
    assert "用法" in invalid[0].data["text"]
