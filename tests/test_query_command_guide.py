"""Drive new public commands from message routing through query/HTML and QQ buttons."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from test_command_routing import make_control

from nonebot_plugin_aawarframe.commands import router
from nonebot_plugin_aawarframe.models.common import Card
from nonebot_plugin_aawarframe.rendering.renderer import CardRenderer


@pytest.fixture
def runtime(monkeypatch):
    card = Card(title="fixture", source="fixture")
    runtime = SimpleNamespace(
        control=make_control(),
        arbitration=SimpleNamespace(query=Mock(return_value=card)),
        rivens=SimpleNamespace(
            ranking=AsyncMock(return_value=card), statistics=AsyncMock(return_value=card)
        ),
        vendors=SimpleNamespace(query=AsyncMock(return_value=card)),
    )
    monkeypatch.setattr(router, "get_runtime", lambda: runtime)
    monkeypatch.setattr(router, "response", AsyncMock(side_effect=lambda card, rt: card))
    return runtime


async def chat(runtime, text):
    routed = runtime.control.route(text, {"/"}, "user")
    assert routed is not None
    return await router.dispatch(*routed)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("/仲裁", ("arbitration", "")),
        ("/仲裁 生存", ("arbitration", "生存")),
        ("/仲裁 今日", ("today_arbitration", "")),
        ("/仲裁 高效", ("efficient_arbitration", "")),
    ],
)
async def test_arbitration_chat(runtime, text, expected):
    await chat(runtime, text)
    runtime.arbitration.query.assert_called_once_with(*expected)


async def test_invalid_reserved_arguments_do_not_query_services(runtime):
    assert "用法：仲裁" in (await chat(runtime, "/仲裁 今日 生存")).extract_plain_text()
    runtime.arbitration.query.assert_not_called()
    assert "紫卡排行" in (await chat(runtime, "/紫卡排行 已洗 0")).extract_plain_text()
    runtime.rivens.ranking.assert_not_awaited()
    runtime.rivens.statistics.assert_not_awaited()


@pytest.mark.parametrize(
    ("text", "page", "sort", "rolled"),
    [
        ("/紫卡排行", 1, "median", False),
        ("/紫卡排行 2 热度", 2, "popularity", False),
        ("/紫卡排行 已洗", 1, "median", True),
        ("/紫卡排行 已洗 2 热度", 2, "popularity", True),
    ],
)
async def test_riven_chat(runtime, text, page, sort, rolled):
    await chat(runtime, text)
    runtime.rivens.ranking.assert_awaited_once_with(page, sort, rerolled=rolled)
    runtime.rivens.statistics.assert_not_awaited()


async def test_multiword_weapon_still_gets_weekly_statistics(runtime):
    await chat(runtime, "/紫卡排行 Twin Grakatas")
    runtime.rivens.statistics.assert_awaited_once_with("Twin Grakatas")


@pytest.mark.parametrize(
    ("name", "feature"),
    [("信条", "tenet_exchange"), ("终幕", "coda_exchange"), ("言录使", "acrithis_shop")],
)
async def test_vendor_short_name_and_usage(runtime, name, feature):
    await chat(runtime, "/" + name)
    runtime.vendors.query.assert_awaited_once_with(feature)
    invalid = await chat(runtime, "/" + name + " extra")
    assert invalid.extract_plain_text() == f"用法：{name}"


@pytest.mark.parametrize("theme", ["lacuna", "relay", "slice"])
async def test_help_from_public_route_to_actual_html(runtime, theme):
    r = CardRenderer()
    overview = await chat(runtime, "/帮助")
    html = r.html(overview, theme=theme)
    assert 'class="command-hint">发送 帮助 指令名，查看用法和参数<' in html
    assert "/帮助" not in html
    for name in ("裂缝", "仲裁", "紫卡排行", "信条", "终幕", "言录使"):
        assert overview.command_names.count(name) == 1 and f">{name}</span>" in html
    for removed in (
        "裂缝 普通",
        "裂缝 钢铁",
        "裂缝 九重天",
        "今日仲裁",
        "高效仲裁",
        "zk",
        "zk已洗",
        "信条兑换",
        "终幕兑换",
        "言录使商店",
    ):
        assert removed not in html
    for name, args in [
        ("裂缝", ["普通", "钢铁", "九重天"]),
        ("仲裁", ["今日", "高效", "生存"]),
        ("紫卡排行", ["已洗", "已洗 2 热度", "伯斯顿"]),
    ]:
        detail = await chat(runtime, f"/帮助 {name}")
        detail_html = r.html(detail, theme=theme)
        assert all(f"{name} {a}" in detail_html for a in args)
        assert "command-hint" not in detail_html
    assert "未找到这个主指令" in (await chat(runtime, "/帮助 zk")).extract_plain_text()


async def test_every_listed_primary_has_help_without_side_effects(runtime):
    for cmd in runtime.control.settings.commands:
        card = await chat(runtime, "/帮助 " + cmd.name)
        assert card.sections and all(row[0].startswith(cmd.name) for row in card.sections[0].rows)
    runtime.arbitration.query.assert_not_called()
    runtime.vendors.query.assert_not_awaited()
