# 作用：验证 rendering 相关行为。
# 编写日期：2026-11-07
# 作者：Aameow

from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from nonebot_plugin_aawarframe.commands import router
from nonebot_plugin_aawarframe.models.arbitration import ArbitrationBoard, ArbitrationEntry
from nonebot_plugin_aawarframe.models.common import Card, CycleDisplay, FissureDisplay, Section
from nonebot_plugin_aawarframe.models.market import MarketBoard, MarketUser, Order
from nonebot_plugin_aawarframe.models.operations import (
    InvasionDisplay,
    OperationBoard,
    OperationTask,
)
from nonebot_plugin_aawarframe.models.relics import (
    PartRelics,
    PartsBoard,
    RelicBoard,
    RelicReference,
    RelicReward,
)
from nonebot_plugin_aawarframe.models.riven_market import RivenListing, RivenMarketBoard
from nonebot_plugin_aawarframe.models.trend import TrendBoard, TrendPeriod, TrendPoint
from nonebot_plugin_aawarframe.rendering.preview_data import PREVIEW_CARDS, get_preview_card
from nonebot_plugin_aawarframe.rendering.renderer import CardRenderer
from nonebot_plugin_aawarframe.rendering.viewmodels import paginate


@pytest.mark.parametrize("theme", ["lacuna", "relay", "slice"])
@pytest.mark.parametrize("feature", sorted({*PREVIEW_CARDS, "steel_fissures", "railjack_fissures"}))
def test_claude_template_renders_each_preview_feature(feature, theme):
    renderer = CardRenderer(theme=theme)
    card = get_preview_card(feature)
    assert renderer._template_name(card) == f"{feature}/claude.html"

    template = renderer.environment.get_template(f"{feature}/claude.html")
    html = template.render(**renderer.template_context(card))
    assert html.lstrip().startswith("<!doctype html>")
    assert f'<html lang="zh-CN" data-theme="{theme}">' in html
    assert "Content-Security-Policy" in html
    assert "By. Aameow" not in html
    assert "北京时间" not in html
    assert '<header class="card__header claude-header"><h1>' in html
    assert "WARFRAME · 国际服" not in html
    assert 'class="header-label"' not in html


def test_only_claude_templates_are_packaged():
    templates = set(CardRenderer().environment.loader.list_templates())
    assert not any(path.endswith("/default.html") for path in templates)
    features = {path.split("/")[0] for path in templates if path.endswith("/claude.html")}
    assert features == {*PREVIEW_CARDS, "steel_fissures", "railjack_fissures"}


def test_claude_subscription_only_emphasizes_the_trigger_section():
    renderer = CardRenderer()
    card = Card(
        title="订阅提醒",
        source="AAWarframe · 订阅提醒",
        sections=[
            Section(title="本次触发的事件", rows=[["已到访"]]),
            Section(title="其他订阅", rows=[["等待中"]]),
        ],
    )
    html = renderer.environment.get_template("card/claude.html").render(
        **renderer.template_context(card)
    )
    assert html.count('class="claude-group subscription-event"') == 1
    assert html.index(">本次触发的事件</h2>") < html.index(">其他订阅</h2>")


@pytest.mark.parametrize("feature", ["bounties", "challenge_bounties"])
def test_claude_bounty_rewards_align_incomplete_stage_probabilities(feature):
    renderer = CardRenderer()
    card = get_preview_card(feature)
    job = card.bounty_items[0]
    job.reward_labels = ["完成奖励"]
    reward = job.rewards[0]
    reward.chances = [0.125, None]
    job.rewards.append(reward.model_copy(update={"chances": [0.0]}))
    html = renderer.environment.get_template(f"{feature}/claude.html").render(
        **renderer.template_context(card)
    )
    assert "完成奖励" in html and "阶段 2" in html
    assert ">12.50%</td>" in html and ">0.00%</td>" in html
    assert html.count('<td class="number">—</td>') == 2


def test_html_escapes_all_external_text():
    card = Card(
        title='<script>alert("x")</script>',
        source="fixture",
        sections=[Section(title="<img src=x>", rows=[["</td><script>evil()</script>"]])],
    )
    html = CardRenderer().html(card)
    assert "<script>" not in html and "&lt;script&gt;" in html
    assert "https://fonts" not in html and 'lang="zh-CN"' in html


def test_pagination_retains_all_rows():
    rows = [[str(i), "说明" * 30] for i in range(70)]
    card = Card(title="长列表", source="fixture", sections=[Section(title="任务", rows=rows)])
    pages = paginate(card)
    assert len(pages) > 1
    assert [row for page in pages for section in page.sections for row in section.rows] == rows
    assert all(sum(len(section.rows) for section in page.sections) <= 12 for page in pages)


async def test_render_concurrency_cache_and_singleflight(monkeypatch):
    import asyncio

    import nonebot_plugin_htmlrender

    running = maximum = calls = 0

    async def render(html, **kwargs):
        nonlocal running, maximum, calls
        assert kwargs["width"] == 1200
        calls += 1
        running += 1
        maximum = max(maximum, running)
        await asyncio.sleep(0.01)
        running -= 1
        return b"jpeg"

    monkeypatch.setattr(nonebot_plugin_htmlrender, "render_html", render)
    renderer = CardRenderer()
    first = Card(title="one", source="fixture")
    await asyncio.gather(*(renderer.render(first) for _ in range(5)))
    assert calls == 1
    await asyncio.gather(*(renderer.render(Card(title=str(i), source="fixture")) for i in range(6)))
    assert maximum == 2
    await renderer.close()


async def test_render_failure_falls_back_to_data_text():
    card = Card(
        title="氏族奖励",
        source="fixture",
        fetched_at=datetime(2026, 12, 9, 20, 0, tzinfo=timezone.utc),
        stale=True,
        sections=[Section(title="奖励", rows=[["Endo", "100"]])],
    )
    runtime = SimpleNamespace(
        renderer=SimpleNamespace(render=AsyncMock(side_effect=RuntimeError("browser down")))
    )
    result = await router.response(card, runtime)
    text = result.extract_plain_text()
    assert "Endo | 100" in text and "过期缓存" in text
    assert text.endswith("获取时间：2026-12-10 04:00:00")


async def test_command_rejects_unknown_parameters_and_isolates_upstream(monkeypatch):
    runtime = SimpleNamespace(
        world=SimpleNamespace(query=AsyncMock(side_effect=OSError("offline")))
    )
    monkeypatch.setattr(router, "get_runtime", lambda: runtime)
    assert "用法：裂缝" in (await router.dispatch("fissures", "extra")).extract_plain_text()
    runtime.world.query.assert_not_awaited()
    assert "暂时不可用" in (await router.dispatch("fissures")).extract_plain_text()


async def test_lifecycle_closes_http_and_resets_runtime(monkeypatch, tmp_path):
    from nonebot_plugin_aawarframe.bootstrap import Runtime
    from nonebot_plugin_aawarframe.config import Config

    runtime = Runtime(Config(aawarframe_cache_dir=tmp_path))
    await runtime.close()
    assert runtime.http.client.is_closed
    assert {p.name for p in tmp_path.iterdir()} == {
        "market-http-queue.sqlite3",
        "registry.sqlite3",
        "resources",
        "subscriptions.sqlite3",
        "wiki.sqlite3",
    }
    assert (tmp_path / "resources/current.json").exists()


def test_fallback_is_concise_and_preserves_provenance():
    from nonebot_plugin_aawarframe.rendering.viewmodels import fallback_text

    card = Card(
        title="长赏金列表",
        source="fixture",
        stale=True,
        sections=[Section(title="奖励", rows=[[str(i), "奖励内容" * 20] for i in range(200)])],
    )
    text = fallback_text(card)
    assert len(text) <= 1800
    assert "仅显示部分结果" in text
    assert "过期缓存" in text and "来源：fixture" in text and "获取时间：" in text


def test_ordinary_text_fallback_has_no_routine_provenance():
    from nonebot_plugin_aawarframe.rendering.viewmodels import fallback_text

    card = Card(
        title="有效结果",
        source="fixture",
        sections=[Section(title="奖励", rows=[["Endo", "100"]])],
    )
    text = fallback_text(card)
    assert "Endo | 100" in text
    assert "来源：" not in text and "获取时间：" not in text
    assert text == card.text()


async def test_network_proxy_routes_regular_http_and_wiki_proxy_is_independent(
    monkeypatch, tmp_path
):
    from nonebot_plugin_aawarframe import bootstrap
    from nonebot_plugin_aawarframe.config import Config

    clients = []

    class FakeHttp:
        def __init__(self, timeout, *, proxy=None, market_queue_path=None):
            self.proxy = proxy
            self.market_queue_path = market_queue_path
            self.client = SimpleNamespace(timeout=None)
            self.closed = False
            clients.append(self)

        async def close(self):
            self.closed = True

    class FakeWikiHttp(FakeHttp):
        def __init__(self, timeout, *, username=None, password=None, proxy=None):
            super().__init__(timeout, proxy=proxy)

    monkeypatch.setattr(bootstrap, "HttpClient", FakeHttp)
    monkeypatch.setattr(bootstrap, "WikiHttpClient", FakeWikiHttp)
    runtime = bootstrap.Runtime(
        Config(
            aawarframe_cache_dir=tmp_path,
            aawarframe_network_proxy="http://proxy.example:3128",
            aawarframe_wiki_proxy="socks5h://127.0.0.1:40000",
        )
    )
    assert runtime.world_provider.http.proxy == "http://proxy.example:3128/"
    assert runtime.market_provider.http.proxy == "http://proxy.example:3128/"
    assert runtime.riven_market_provider.http.proxy == "http://proxy.example:3128/"
    assert runtime.images.http.proxy == "http://proxy.example:3128/"
    assert runtime.world_provider.http is runtime.market_provider.http
    assert runtime.wiki_http.proxy == "socks5h://127.0.0.1:40000"
    assert runtime.http.market_queue_path == tmp_path / "market-http-queue.sqlite3"
    assert runtime.wiki_http.market_queue_path is None
    await runtime.close()
    assert all(client.closed for client in clients)


async def test_wiki_proxy_falls_back_to_network_proxy_then_direct(monkeypatch, tmp_path):
    from nonebot_plugin_aawarframe import bootstrap
    from nonebot_plugin_aawarframe.config import Config

    class FakeHttp:
        def __init__(self, timeout, *, proxy=None, market_queue_path=None):
            self.proxy = proxy
            self.client = SimpleNamespace(timeout=None)

        async def close(self):
            pass

    class FakeWikiHttp(FakeHttp):
        def __init__(self, timeout, *, username=None, password=None, proxy=None):
            super().__init__(timeout, proxy=proxy)

    monkeypatch.setattr(bootstrap, "HttpClient", FakeHttp)
    monkeypatch.setattr(bootstrap, "WikiHttpClient", FakeWikiHttp)
    runtime = bootstrap.Runtime(
        Config(
            aawarframe_cache_dir=tmp_path / "fallback",
            aawarframe_network_proxy="http://proxy.example:3128",
        )
    )
    assert runtime.wiki_http.proxy == "http://proxy.example:3128/"
    await runtime.close()

    direct = bootstrap.Runtime(Config(aawarframe_cache_dir=tmp_path / "direct"))
    assert direct.wiki_http.proxy is None
    await direct.close()


def test_network_proxy_rejects_invalid_protocol():
    import pytest
    from pydantic import ValidationError

    from nonebot_plugin_aawarframe.config import Config

    with pytest.raises(ValidationError):
        Config(aawarframe_network_proxy="file:///tmp/proxy")


async def test_render_cache_uses_stable_data_and_ten_second_time_buckets(monkeypatch):
    import asyncio
    from datetime import datetime, timedelta, timezone

    import nonebot_plugin_htmlrender

    from nonebot_plugin_aawarframe.models.common import CycleDisplay
    from nonebot_plugin_aawarframe.services.cycles import remaining_clock

    now = [datetime(2026, 11, 19, 12, 0, 0, tzinfo=timezone.utc)]
    calls = 0

    async def render(html, **kwargs):
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.001)
        return b"jpeg"

    monkeypatch.setattr(nonebot_plugin_htmlrender, "render_html", render)

    expiry = now[0] + timedelta(minutes=5)

    def make_card():
        return Card(
            title="周期",
            source="fixture",
            fetched_at=now[0],
            cycle_items=[
                CycleDisplay(
                    name="地球",
                    state="白天",
                    next_state="黑夜",
                    remaining_short=remaining_clock(expiry, now[0]),
                    expiry=expiry,
                )
            ],
            render_cache_until=expiry,
        )

    renderer = CardRenderer(now_provider=lambda: now[0])
    await renderer.render(make_card())
    now[0] += timedelta(seconds=2)
    await renderer.render(make_card())
    assert calls == 1
    assert renderer.metrics["cache_hits"] == 1

    now[0] += timedelta(seconds=10)
    await renderer.render(make_card())
    assert calls == 2
    assert renderer.metrics["render_count"] == 2
    assert renderer.metrics["cache_misses"] == 2
    assert renderer.metrics["cache_hit_rate"] == 1 / 3
    assert renderer.metrics["average_render_seconds"] > 0
    assert renderer.metrics["p95_render_seconds"] > 0
    assert renderer.metrics["max_concurrent_renders"] == 1
    await renderer.close()


async def test_render_cache_ttl_never_crosses_card_transition(monkeypatch):
    from datetime import datetime, timedelta, timezone

    import nonebot_plugin_htmlrender

    now = datetime(2026, 11, 19, 12, 0, 0, tzinfo=timezone.utc)
    monotonic_time = [100.0]

    async def render(html, **kwargs):
        return b"jpeg"

    monkeypatch.setattr(nonebot_plugin_htmlrender, "render_html", render)
    expiry = now + timedelta(seconds=4)
    renderer = CardRenderer(
        now_provider=lambda: now,
        cache_clock=lambda: monotonic_time[0],
    )
    card = Card(
        title="即将切换",
        source="fixture",
        fetched_at=now,
        render_cache_until=expiry,
    )
    await renderer.render(card)
    cached = next(iter(renderer.cache.entries.values()))
    assert cached[1] == 104.0
    await renderer.close()


async def test_render_does_not_cache_when_transition_passes_during_screenshot(monkeypatch):
    from datetime import datetime, timedelta, timezone

    import nonebot_plugin_htmlrender

    now = [datetime(2026, 11, 19, 12, 0, 0, tzinfo=timezone.utc)]
    expiry = now[0] + timedelta(seconds=4)

    async def render(html, **kwargs):
        now[0] += timedelta(seconds=5)
        return b"jpeg"

    monkeypatch.setattr(nonebot_plugin_htmlrender, "render_html", render)
    renderer = CardRenderer(now_provider=lambda: now[0])
    await renderer.render(
        Card(
            title="即将切换",
            source="fixture",
            fetched_at=now[0],
            render_cache_until=expiry,
        )
    )
    assert not renderer.cache.entries
    await renderer.close()


@pytest.mark.parametrize(
    ("card", "width"),
    [
        pytest.param(
            Card(
                title="裂缝", source="fixture", fissure_mode="normal", page_number=1, total_pages=1
            ),
            1200,
            id="裂缝",
        ),
        pytest.param(
            Card(title="地球", source="fixture", bounty_mode=True, page_number=1, total_pages=1),
            1200,
            id="地球赏金",
        ),
        pytest.param(
            Card(
                title="词条",
                source="fixture",
                attribute_rows=[("CC", "暴击几率")],
                page_number=1,
                total_pages=1,
            ),
            1200,
            id="词条",
        ),
        pytest.param(
            Card(
                title="遗物",
                source="fixture",
                relic_board=RelicBoard(name="Lith A1", vaulted=False, rewards=[]),
                page_number=1,
                total_pages=1,
            ),
            1200,
            id="遗物",
        ),
        pytest.param(
            Card(
                title="入侵",
                source="fixture",
                operation_board=OperationBoard(
                    kind="invasions",
                    invasions=[
                        InvasionDisplay(
                            node="Cassini",
                            planet="土星",
                            mission_type="生存",
                            attacker="Corpus",
                            defender="Grineer",
                            attacker_percent=50,
                            defender_percent=50,
                        )
                    ],
                ),
                page_number=1,
                total_pages=1,
            ),
            1200,
            id="入侵",
        ),
        pytest.param(
            Card(
                title="地球周期",
                source="fixture",
                cycle_items=[
                    CycleDisplay(
                        name="地球",
                        state="白天",
                        next_state="黑夜",
                        expiry=datetime(2026, 11, 19, tzinfo=timezone.utc),
                    )
                ],
                page_number=1,
                total_pages=1,
            ),
            1200,
            id="周期卡片",
        ),
    ],
)
async def test_cards_use_their_template_width_and_natural_height(monkeypatch, card, width):
    import nonebot_plugin_htmlrender

    render = AsyncMock(return_value=b"jpeg")
    monkeypatch.setattr(nonebot_plugin_htmlrender, "render_html", render)

    renderer = CardRenderer()
    try:
        assert await renderer.render(card) == [b"jpeg"]
        kwargs = render.await_args.kwargs
        assert kwargs["width"] == width
        assert kwargs["height"] is None
    finally:
        await renderer.close()


def test_each_feature_resolves_its_own_complete_template():
    renderer = CardRenderer()
    generic = Card(title="普通卡片", source="fixture")
    cycles = Card(
        title="环境周期",
        source="fixture",
        cycle_items=[
            CycleDisplay(
                name="地球",
                state="白天",
                next_state="黑夜",
                remaining_short="10m",
                expiry=datetime(2026, 12, 5, tzinfo=timezone.utc),
            )
        ],
    )

    generic_name = renderer._template_name(generic)
    cycles_name = renderer._template_name(cycles)
    assert generic_name == "card/claude.html"
    assert cycles_name == "cycles/claude.html"
    generic_source = renderer.environment.loader.get_source(renderer.environment, generic_name)[1]
    cycles_source = renderer.environment.loader.get_source(renderer.environment, cycles_name)[1]
    assert Path(generic_source).parts[-2:] == ("card", "claude.html")
    assert Path(cycles_source).parts[-2:] == ("cycles", "claude.html")
    assert generic_source != cycles_source


async def test_jpeg_render_uses_quality_92_and_retries_until_under_limit(monkeypatch):
    import nonebot_plugin_htmlrender

    qualities = []
    payloads = {92: b"x" * 11, 86: b"x" * 9}

    async def render(html, **kwargs):
        qualities.append(kwargs["quality"])
        return payloads[kwargs["quality"]]

    monkeypatch.setattr(nonebot_plugin_htmlrender, "render_html", render)
    monkeypatch.setattr("nonebot_plugin_aawarframe.rendering.renderer.MAX_IMAGE_BYTES", 10)
    renderer = CardRenderer()
    try:
        result = await renderer.render(Card(title="JPEG", source="fixture"))
        assert result == [b"x" * 9]
        assert qualities == [92, 86]
    finally:
        await renderer.close()


async def test_jpeg_render_fails_when_minimum_quality_exceeds_limit(monkeypatch):
    import nonebot_plugin_htmlrender

    qualities = []

    async def render(html, **kwargs):
        qualities.append(kwargs["quality"])
        return b"x" * 11

    monkeypatch.setattr(nonebot_plugin_htmlrender, "render_html", render)
    monkeypatch.setattr("nonebot_plugin_aawarframe.rendering.renderer.MAX_IMAGE_BYTES", 10)
    renderer = CardRenderer()
    try:
        with pytest.raises(RuntimeError, match="20 MB QQ upload limit"):
            await renderer.render(Card(title="JPEG", source="fixture"))
        assert qualities == [92, 86, 80, 74, 70]
    finally:
        await renderer.close()


async def test_jpeg_render_passes_native_format_and_quality(monkeypatch):
    import nonebot_plugin_htmlrender

    render = AsyncMock(return_value=b"jpeg")
    monkeypatch.setattr(nonebot_plugin_htmlrender, "render_html", render)
    renderer = CardRenderer()
    try:
        assert await renderer.render(Card(title="JPEG", source="fixture")) == [b"jpeg"]
        kwargs = render.await_args.kwargs
        assert kwargs["image_format"] == "jpeg"
        assert kwargs["quality"] == 92
        assert kwargs["width"] == 1200
        assert kwargs["height"] is None
    finally:
        await renderer.close()


async def test_render_offloads_blocking_preparation_and_skips_template_on_cache_hit(monkeypatch):
    import asyncio
    import threading
    import time

    import nonebot_plugin_htmlrender

    loop_thread = threading.get_ident()
    worker_threads = set()
    template_calls = 0
    ticks = 0

    async def render(html, **kwargs):
        await asyncio.sleep(0)
        return b"jpeg"

    monkeypatch.setattr(nonebot_plugin_htmlrender, "render_html", render)
    renderer = CardRenderer()

    original_fingerprint = renderer._asset_fingerprint

    def fingerprint():
        worker_threads.add(threading.get_ident())
        time.sleep(0.02)
        return original_fingerprint()

    monkeypatch.setattr(renderer, "_asset_fingerprint", fingerprint)

    original_cache_key = renderer._cache_key

    def cache_key(*args, **kwargs):
        worker_threads.add(threading.get_ident())
        return original_cache_key(*args, **kwargs)

    monkeypatch.setattr(renderer, "_cache_key", cache_key)

    original_html = renderer.html

    def html(*args, **kwargs):
        nonlocal template_calls
        template_calls += 1
        worker_threads.add(threading.get_ident())
        time.sleep(0.03)
        return original_html(*args, **kwargs)

    monkeypatch.setattr(renderer, "html", html)

    async def heartbeat():
        nonlocal ticks
        while True:
            ticks += 1
            await asyncio.sleep(0.002)

    ticker = asyncio.create_task(heartbeat())
    card = Card(title="offload", source="fixture")
    try:
        await renderer.render(card)
        first_template_calls = template_calls
        await renderer.render(card)
        assert template_calls == first_template_calls == 1
        assert worker_threads
        assert loop_thread not in worker_threads
        assert ticks >= 5
    finally:
        ticker.cancel()
        await asyncio.gather(ticker, return_exceptions=True)
        await renderer.close()


def test_shared_layout_macro_renders_centered_title_and_pagination():
    renderer = CardRenderer()
    template = renderer.environment.from_string(
        "{% from 'shared/layout.html' import claude_header, card_footer %}"
        "{{ claude_header(card) }}{{ card_footer(card, 1, 3) }}"
    )
    html = template.render(card=Card(title="模板测试", source="fixture"), page=1, total=3)
    assert '<header class="card__header claude-header"><h1>模板测试</h1></header>' in html
    assert "1 / 3 页" in html
    assert "By. Aameow" not in html


def test_asset_fingerprint_tracks_css_and_html_changes(monkeypatch, tmp_path):
    import nonebot_plugin_aawarframe.rendering.renderer as renderer_module

    root = tmp_path / "rendering"
    html_root = root / "html"
    html_root.mkdir(parents=True)
    template = html_root / "card" / "claude.html"
    stylesheet = html_root / "shared" / "base.css"
    template.parent.mkdir()
    stylesheet.parent.mkdir()
    template.write_text("<html>one</html>", encoding="utf-8")
    stylesheet.write_text("body { color: black; }", encoding="utf-8")
    monkeypatch.setattr(renderer_module, "ROOT", root)

    renderer = CardRenderer()
    first = renderer._asset_fingerprint()
    stylesheet.write_text("body { color: white; }", encoding="utf-8")
    second = renderer._asset_fingerprint()
    assert first != second

    template.write_text("<html>two</html>", encoding="utf-8")
    third = renderer._asset_fingerprint()
    assert second != third


def test_claude_cycles_template_renders_state_sections_and_footer():
    renderer = CardRenderer()
    card = Card(
        title="环境周期",
        source="Warframe WorldState",
        fetched_at=datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc),
        stale=True,
        cycle_items=[
            CycleDisplay(
                name="夜灵平原",
                state="白天",
                next_state="黑夜",
                remaining="12 分钟",
                remaining_short="12:00",
                expiry=datetime(2026, 12, 9, 12, 30, tzinfo=timezone.utc),
                tone="day",
            ),
            CycleDisplay(
                name="奥布山谷",
                state="冷冻",
                next_state="温暖",
                remaining="99 分钟",
                remaining_short="99:99",
                expiry=datetime(2026, 12, 9, 13, 0, tzinfo=timezone.utc),
                tone="cold",
                available=False,
            ),
        ],
        sections=[
            Section(
                title="补充信息",
                columns=["区域", "说明"],
                rows=[["魔胎之境", "当前状态正常"]],
                notes=["此处为附加说明"],
            )
        ],
        notes=["数据来自公开世界状态。"],
    )

    template = renderer.environment.get_template("cycles/claude.html")
    html = template.render(**renderer.template_context(card, page=1, total=2))

    assert "数据来源" not in html and "ENVIRONMENT CYCLE" not in html
    assert "12:00" in html
    assert "→ 黑夜" in html
    assert "20:30:00" in html
    assert "暂时无法获取状态" in html
    assert "99:99" not in html
    assert "99 分钟" not in html
    assert "冷冻" not in html
    assert "补充信息" in html and "当前状态正常" in html
    assert "此处为附加说明" in html
    assert "数据来自公开世界状态。" in html
    assert "1 / 2 页" in html
    assert "暂未更新，当前显示上次记录。" in html


def test_claude_cycles_template_uses_hero_layout_for_one_item():
    renderer = CardRenderer()
    card = Card(
        title="环境周期",
        source="fixture",
        cycle_items=[
            CycleDisplay(
                name="夜灵平原",
                state="白天",
                next_state="黑夜",
                remaining="12 分钟",
                remaining_short="12:00",
                expiry=datetime(2026, 12, 9, 12, 30, tzinfo=timezone.utc),
                tone="day",
            )
        ],
    )

    html = renderer.environment.get_template("cycles/claude.html").render(
        **renderer.template_context(card)
    )
    assert 'class="cycles cycles--single"' in html


def _claude_fissure(
    tier: str,
    tier_key: str,
    node: str,
    *,
    mission: str = "歼灭",
    faction: str = "Grineer",
    remaining: str = "12 分钟",
    remaining_short: str = "12:00",
    urgent: bool = False,
) -> FissureDisplay:
    return FissureDisplay(
        tier=tier,
        tier_key=tier_key,
        node=node,
        planet="地球",
        mission=mission,
        faction=faction,
        remaining=remaining,
        remaining_short=remaining_short,
        expiry=datetime(2026, 12, 9, 12, 34, 56, tzinfo=timezone.utc),
        urgent=urgent,
    )


@pytest.mark.parametrize(
    ("template_name", "mode", "header"),
    [
        ("fissures/claude.html", "normal", "虚空裂缝"),
        ("steel_fissures/claude.html", "steel", "钢铁裂缝"),
        ("railjack_fissures/claude.html", "railjack", "九重天裂缝"),
    ],
)
def test_claude_fissure_templates_render_shared_board(template_name, mode, header):
    renderer = CardRenderer()
    card = Card(
        title=header,
        source="fixture",
        fissure_mode=mode,
        item_total=7,
        fissure_items=[
            _claude_fissure("古纪", "VoidT1", "T1 Node"),
            _claude_fissure("中纪", "VoidT2", "T2 Node"),
            _claude_fissure("后纪", "VoidT3", "T3 Node"),
            _claude_fissure("前纪", "VoidT4", "T4 Node"),
            _claude_fissure("全能", "VoidT6", "T6 Node"),
            _claude_fissure("安魂", "VoidT5", "T5 Node"),
            _claude_fissure("未知等级", "unknown", "Unknown Node"),
        ],
    )

    html = renderer.environment.get_template(template_name).render(
        **renderer.template_context(card)
    )

    assert f"<h1>{header}</h1>" in html
    assert "共 7 个进行中任务" in html
    assert 'data-tier="unknown"' in html
    assert "其他" in html
    assert "Unknown Node" in html
    assert "12:00" in html
    assert "20:34:56 结束" in html

    positions = {
        key: html.index(f'data-tier="{key}"')
        for key in ("VoidT1", "VoidT2", "VoidT3", "VoidT4", "VoidT5", "VoidT6")
    }
    left_column = html.index('data-column="left"')
    right_column = html.index('data-column="right"')
    if mode == "railjack":
        wide_column = html.index('data-column="wide"')
        assert left_column < positions["VoidT1"] < positions["VoidT2"] < right_column
        assert right_column < positions["VoidT3"] < positions["VoidT4"] < wide_column
        assert wide_column < positions["VoidT5"] < positions["VoidT6"]
    else:
        assert left_column < positions["VoidT1"] < positions["VoidT2"] < positions["VoidT3"]
        assert positions["VoidT3"] < right_column
        assert right_column < positions["VoidT4"] < positions["VoidT6"] < positions["VoidT5"]
    assert positions["VoidT5"] < html.index('data-tier="unknown"')


def test_claude_fissure_rows_prioritize_short_time_and_mark_urgent():
    renderer = CardRenderer()
    card = Card(
        title="虚空裂缝",
        source="fixture",
        fissure_mode="normal",
        item_total=2,
        fissure_items=[
            _claude_fissure(
                "古纪",
                "VoidT1",
                "Urgent Node",
                remaining="2 分钟",
                remaining_short="",
                urgent=True,
            ),
            _claude_fissure(
                "古纪",
                "VoidT1",
                "Regular Node",
                remaining="1 小时 20 分钟",
                remaining_short="01:20",
            ),
        ],
    )

    html = renderer.environment.get_template("fissures/claude.html").render(
        **renderer.template_context(card)
    )

    urgent_row = html.split('class="fissure-row fissure-row--urgent"', 1)[1].split("</article>", 1)[
        0
    ]
    assert "2 分钟" in urgent_row
    assert "20:34:56 结束" in urgent_row
    assert "即将结束" in urgent_row
    assert "01:20" in html
    assert "1 小时 20 分钟" not in html
    assert "Urgent Node" in urgent_row


def test_claude_fissure_template_shows_empty_state_without_columns():
    renderer = CardRenderer()
    card = Card(
        title="虚空裂缝",
        source="fixture",
        fissure_mode="normal",
        item_total=0,
        fissure_items=[],
    )

    html = renderer.environment.get_template("fissures/claude.html").render(
        **renderer.template_context(card)
    )

    assert "当前暂无任务" in html
    assert 'data-column="left"' not in html
    assert 'data-column="right"' not in html


def test_claude_fissure_templates_use_shared_structure_and_styles():
    renderer = CardRenderer()
    for feature in ("fissures", "steel_fissures", "railjack_fissures"):
        source, _, _ = renderer.environment.loader.get_source(
            renderer.environment, f"{feature}/claude.html"
        )
        assert "{% from 'shared/fissures_claude.html' import fissure_board %}" in source
        assert "{% include 'shared/features/fissures-claude.css' %}" in source
        renderer.environment.get_template(f"{feature}/claude.html")
    renderer.environment.get_template("shared/fissures_claude.html")
    renderer.environment.get_template("shared/features/fissures-claude.css")


def _claude_arbitration_entry(
    node_id: str,
    node: str,
    start: datetime,
    *,
    label: str = "",
    grade: str = "A",
    vitus_per_minute: float = 1.26,
    remaining: str = "",
) -> ArbitrationEntry:
    return ArbitrationEntry(
        node_id=node_id,
        node=node,
        planet="地球",
        mission="生存",
        faction="Grineer",
        time=start,
        remaining=remaining,
        label=label,
        grade=grade,
        vitus_per_minute=vitus_per_minute,
    )


def test_claude_arbitration_current_mode_is_a_single_hero_card():
    renderer = CardRenderer()
    card = Card(
        title="仲裁",
        source="fixture",
        arbitration_board=ArbitrationBoard(
            current=True,
            entries=[
                _claude_arbitration_entry(
                    "SolNode1",
                    "当前节点",
                    datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc),
                    label="当前",
                    grade="S",
                    vitus_per_minute=2.56,
                    remaining="32分10秒",
                ),
                _claude_arbitration_entry(
                    "SolNode2",
                    "下一场节点",
                    datetime(2026, 12, 9, 13, 0, tzinfo=timezone.utc),
                    label="下一场",
                ),
            ],
        ),
    )

    html = renderer.environment.get_template("arbitration/claude.html").render(
        **renderer.template_context(card)
    )

    assert 'class="arbitration-current"' in html
    assert "当前节点" in html
    assert "当前" in html
    assert "32分10秒" in html
    assert "grade-badge--s" in html
    assert ">S</span>" in html
    assert "2.6" in html
    assert "下一场节点" not in html
    assert "12-09 20:00" in html or "2026-12-09 20:00" in html


def test_claude_arbitration_schedule_sorts_entries_and_formats_metrics():
    renderer = CardRenderer()
    card = Card(
        title="今日仲裁",
        source="fixture",
        arbitration_board=ArbitrationBoard(
            current=False,
            entries=[
                _claude_arbitration_entry(
                    "SolNode2",
                    "第二个节点",
                    datetime(2026, 12, 9, 13, 0, tzinfo=timezone.utc),
                    grade="B",
                    vitus_per_minute=0.04,
                ),
                _claude_arbitration_entry(
                    "SolNode1",
                    "第一个节点",
                    datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc),
                    grade="S",
                    vitus_per_minute=2.56,
                ),
            ],
        ),
    )

    html = renderer.environment.get_template("arbitration/claude.html").render(
        **renderer.template_context(card)
    )

    assert html.index("第一个节点") < html.index("第二个节点")
    assert "grade-badge--s" in html and "grade-badge--b" in html
    assert ">S</span>" in html and ">B</span>" in html
    assert "2.6" in html and "0.0" in html
    assert "Vitus / 分钟" in html
    assert "12-09" in html and "20:00" in html and "21:00" in html


def test_claude_arbitration_template_handles_empty_board_and_shared_styles():
    renderer = CardRenderer()
    card = Card(
        title="仲裁",
        source="fixture",
        arbitration_board=ArbitrationBoard(current=False, entries=[]),
    )

    html = renderer.environment.get_template("arbitration/claude.html").render(
        **renderer.template_context(card)
    )
    source, _, _ = renderer.environment.loader.get_source(
        renderer.environment, "arbitration/claude.html"
    )

    assert "时间表中暂无符合条件的任务" in html
    assert "{% include 'shared/base.css' %}" in source
    assert "{% include 'shared/features/arbitration-claude.css' %}" in source
    renderer.environment.get_template("shared/features/arbitration-claude.css")


def _claude_market_order(
    order_id: str,
    order_type: str,
    platinum: int,
    quantity: int,
    per_trade: int,
    *,
    user: MarketUser | None = None,
    rank: int | None = None,
    subtype: str | None = None,
) -> Order:
    return Order(
        id=order_id,
        type=order_type,
        platinum=platinum,
        quantity=quantity,
        perTrade=per_trade,
        rank=rank,
        subtype=subtype,
        visible=True,
        updatedAt=datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc),
        user=user,
    )


def test_claude_market_template_renders_item_and_sell_buy_orders():
    renderer = CardRenderer()
    card = Card(
        title="川流不息 Prime",
        source="fixture",
        market_board=MarketBoard(
            name="川流不息 Prime",
            description="战甲技能效率 MOD",
            image="data:image/png;base64,ZmFrZQ==",
            rank=8,
            max_rank=10,
            subtype="Prime",
            sell=[
                _claude_market_order(
                    "sell-1",
                    "sell",
                    5,
                    12,
                    2,
                    user=MarketUser(
                        ingameName="SellerInGame",
                        status="ingame",
                        platform="pc",
                    ),
                    rank=8,
                    subtype="Prime",
                ),
                _claude_market_order(
                    "sell-2",
                    "sell",
                    12,
                    9,
                    3,
                    user=None,
                ),
            ],
            buy=[
                _claude_market_order(
                    "buy-1",
                    "buy",
                    16,
                    20,
                    4,
                    user=MarketUser(
                        ingameName="BuyerOnline",
                        status="online",
                        platform="pc",
                    ),
                ),
            ],
        ),
    )

    html = renderer.environment.get_template("market/claude.html").render(
        **renderer.template_context(card)
    )

    assert '<img class="market-item__image" src="data:image/png;base64,ZmFrZQ=="' in html
    assert "川流不息 Prime" in html
    assert "等级 8 / 10" in html
    assert "战甲技能效率 MOD" not in html
    assert html.index("<h2>卖家</h2>") < html.index("<h2>买家</h2>")
    assert html.index("SellerInGame") < html.index("BuyerOnline")
    assert "游戏中" in html
    assert "在线" in html
    assert "SellerInGame" in html
    assert "—" in html
    assert "等级 8" in html
    assert "Prime" in html
    assert '<td class="market-orders__unit-price">2.5</td>' in html
    assert '<td class="market-orders__total-price">5</td>' in html
    assert '<td class="market-orders__unit-price">4</td>' in html
    assert '<td class="market-orders__total-price">16</td>' in html
    assert '<td class="market-orders__number">12 / 2</td>' in html
    assert '<td class="market-orders__number">20 / 4</td>' in html
    assert "<th>玩家 / 状态</th>" in html and "<th>库存 / 每次</th>" in html
    assert "market-orders__unit-price" in html
    assert "单价 / 白金" in html and "总价 / 白金" in html
    assert "<span>最低卖单 · 单价</span><strong>2.5</strong>" in html
    assert "<span>最高买单 · 单价</span><strong>4</strong>" in html
    assert "挂单快照" not in html and "非已成交价格" not in html
    assert "数据暂未更新" not in html and 'class="card__footer"' not in html
    stale = renderer.html(card.model_copy(update={"stale": True}))
    assert "数据暂未更新" in stale
    assert "挂单快照" not in stale and "非已成交价格" not in stale


@pytest.mark.parametrize(
    ("feature", "width"),
    [
        ("arbitration", 1200),
        ("archimedea", 1200),
        ("archon", 1200),
        ("attributes", 1200),
        ("bounties", 1200),
        ("card", 1200),
        ("challenge_bounties", 1200),
        ("commands", 1200),
        ("cycles", 1200),
        ("fissures", 1200),
        ("invasions", 1200),
        ("market", 1200),
        ("nightwave", 1200),
        ("parts", 1200),
        ("railjack_fissures", 1200),
        ("relics", 1200),
        ("riven_analysis", 1200),
        ("riven_market", 1200),
        ("riven_values", 1200),
        ("sortie", 1200),
        ("steel_fissures", 1200),
        ("trend", 1200),
        ("void_trader", 1200),
        ("weekly", 1200),
        ("weekly_incarnons", 1200),
    ],
)
async def test_jpeg_viewport_matches_card_template(monkeypatch, feature, width):
    import nonebot_plugin_htmlrender

    screenshot = AsyncMock(return_value=b"jpeg")
    monkeypatch.setattr(nonebot_plugin_htmlrender, "render_html", screenshot)
    renderer = CardRenderer()
    card = get_preview_card("weekly" if feature == "weekly_incarnons" else feature)
    if feature == "weekly_incarnons":
        card.sections[0].columns = ["轮换周", "武器一", "武器二", "武器三", "武器四", "武器五"]
    try:
        assert await renderer.render(card) == [b"jpeg"]
        assert screenshot.await_args.kwargs["width"] == width
    finally:
        await renderer.close()


def test_claude_riven_market_template_renders_prices_statuses_and_stats():
    renderer = CardRenderer()
    listing = RivenListing(
        seller="<Tenno>",
        status="游戏中",
        price=1234,
        price_type="一口价",
        rank=8,
        mastery=15,
        rolls=27,
        positives=["多重射击 +120%"],
        negatives=["弹匣容量 -24%"],
    )
    card = Card(
        title="布莱顿 Prime · 紫卡挂单",
        source="fixture",
        stale=True,
        notes=["测试备注"],
        riven_market_board=RivenMarketBoard(
            weapon="布莱顿 Prime",
            positive_filter="多重射击",
            negative_filter="任意负面",
            listings=[
                listing,
                listing.model_copy(update={"status": "离线", "negatives": []}),
            ],
        ),
    )
    template = renderer.environment.get_template("riven_market/claude.html")
    html = template.render(**renderer.template_context(card, page=2, total=3))

    assert 'class="riven-listings"' in html
    assert "&lt;Tenno&gt;" in html
    assert "1,234</strong> 白金" in html
    assert "一口价" in html
    assert 'riven-status--ingame">游戏中' in html
    assert 'class="riven-status">离线' in html
    assert "等级 8" in html and "段位 15" in html and "27 洗" in html
    assert 'riven-stat--positive">多重射击 +120%' in html
    assert 'riven-stat--negative">弹匣容量 -24%' in html
    assert 'riven-stat--neutral">无负面' in html
    assert "任意负面" in html and "暂未更新" in html and "测试备注" in html
    assert html.count("2 / 3 页") == 1

    card.riven_market_board.listings = [listing]
    assert 'class="riven-listings riven-listings--single"' in template.render(
        **renderer.template_context(card)
    )
    card.riven_market_board.listings.clear()
    empty_html = template.render(**renderer.template_context(card))
    assert 'class="riven-empty">暂无符合条件的挂单。' in empty_html
    assert '<article class="riven-listing">' not in empty_html


def test_claude_market_template_omits_empty_image_and_handles_missing_max_rank():
    renderer = CardRenderer()
    card = Card(
        title="测试物品",
        source="fixture",
        market_board=MarketBoard(
            name="测试物品",
            image="",
            rank=7,
            max_rank=None,
            subtype=None,
        ),
    )

    html = renderer.environment.get_template("market/claude.html").render(
        **renderer.template_context(card)
    )

    assert '<img class="market-item__image"' not in html
    assert "等级 7 / —" in html
    assert '<p class="market-item__subtype">' not in html


def test_claude_market_template_shows_empty_state_for_both_order_sides():
    renderer = CardRenderer()
    card = Card(
        title="无挂单物品",
        source="fixture",
        market_board=MarketBoard(
            name="无挂单物品",
            sell=[],
            buy=[],
        ),
    )

    html = renderer.environment.get_template("market/claude.html").render(
        **renderer.template_context(card)
    )

    assert html.count("暂无符合条件的在线挂单。") == 2
    assert '<table class="market-orders">' not in html


def test_claude_market_template_uses_shared_base_and_feature_styles():
    renderer = CardRenderer()
    source, _, _ = renderer.environment.loader.get_source(
        renderer.environment, "market/claude.html"
    )

    assert "{% include 'shared/base.css' %}" in source
    assert "{% include 'shared/features/market-claude.css' %}" in source
    renderer.environment.get_template("market/claude.html")
    renderer.environment.get_template("shared/features/market-claude.css")


def _claude_trend_point(day: int, *, volume: int, price: float | None) -> TrendPoint:
    return TrendPoint(
        time=datetime(2026, 12, day, 12, 0, tzinfo=timezone.utc),
        volume=volume,
        price=price,
    )


def test_claude_trend_template_renders_precomputed_chart_coordinates():
    renderer = CardRenderer()
    period = TrendPeriod(
        title="近 7 天",
        volume=13,
        average=11.25,
        points=[
            _claude_trend_point(1, volume=5, price=10.0),
            _claude_trend_point(2, volume=8, price=12.0),
            _claude_trend_point(3, volume=0, price=None),
        ],
    )
    card = Card(
        title="川流不息 Prime 成交趋势",
        source="fixture",
        trend_board=TrendBoard(
            name="川流不息 Prime",
            rank=8,
            max_rank=10,
            subtype="Prime",
            periods=[period],
        ),
    )
    context = renderer.template_context(card)
    chart = context["trend_charts"][0][1]
    html = renderer.environment.get_template("trend/claude.html").render(**context)

    assert "川流不息 Prime" in html
    assert "等级 8 / 10" in html
    assert "Prime" in html
    assert "近 7 天" in html
    assert ">13</strong>" in html
    assert "11.25" in html and "白金" in html
    assert 'viewBox="0 0 1000 400"' in html
    assert chart["path"] in html
    assert f'cx="{chart["dots"][0]["x"]}"' in html
    assert f'y1="{chart["prices"][0]["y"]}"' in html
    assert f'x="{chart["ticks"][0]["x"]}"' in html
    assert html.count('<rect class="trend-volume-bar"') == 2
    assert 'text-anchor="start"' in html
    assert 'text-anchor="middle"' in html
    assert 'text-anchor="end"' in html


def test_claude_trend_template_shows_empty_state_for_empty_points_and_none_average():
    renderer = CardRenderer()
    card = Card(
        title="成交趋势",
        source="fixture",
        trend_board=TrendBoard(
            name="测试物品",
            periods=[
                TrendPeriod(
                    title="近 7 天",
                    volume=0,
                    average=None,
                    points=[],
                )
            ],
        ),
    )
    context = renderer.template_context(card)
    chart = context["trend_charts"][0][1]
    html = renderer.environment.get_template("trend/claude.html").render(**context)

    assert chart == {
        "path": "",
        "dots": [],
        "bars": [],
        "ticks": [],
        "prices": [],
        "volume_max": "0",
    }
    assert "暂无成交记录" in html
    assert "viewBox=" not in html
    assert '<div class="trend-chart-panel">' not in html
    assert "—" in html
    assert "等级" not in html
    assert '<div class="trend-context">' not in html


def test_claude_trend_template_keeps_volume_chart_when_prices_are_missing():
    renderer = CardRenderer()
    card = Card(
        title="成交趋势",
        source="fixture",
        trend_board=TrendBoard(
            name="测试物品",
            periods=[
                TrendPeriod(
                    title="近 24 小时",
                    volume=6,
                    average=None,
                    points=[
                        _claude_trend_point(1, volume=6, price=None),
                    ],
                )
            ],
        ),
    )
    context = renderer.template_context(card)
    chart = context["trend_charts"][0][1]
    html = renderer.environment.get_template("trend/claude.html").render(**context)

    assert chart["path"] == ""
    assert 'viewBox="0 0 1000 400"' in html
    assert '<rect class="trend-volume-bar"' in html
    assert '<path class="trend-price-line"' not in html
    assert "暂无成交记录" not in html


def test_claude_trend_template_uses_shared_base_and_feature_styles():
    renderer = CardRenderer()
    source, _, _ = renderer.environment.loader.get_source(renderer.environment, "trend/claude.html")

    assert "{% include 'shared/base.css' %}" in source
    assert "{% include 'shared/features/trend-claude.css' %}" in source
    renderer.environment.get_template("trend/claude.html")
    renderer.environment.get_template("shared/features/trend-claude.css")


def _claude_operation_task(
    number: int,
    mission: str,
    *,
    node: str = "水星接合点",
    planet: str = "水星",
    modifier: str = "",
) -> OperationTask:
    return OperationTask(
        number=number,
        mission=mission,
        node=node,
        planet=planet,
        modifier=modifier,
    )


def test_claude_sortie_template_renders_reward_countdown_and_ordered_tasks():
    renderer = CardRenderer()
    card = Card(
        title="每日突击",
        source="fixture",
        stale=True,
        operation_board=OperationBoard(
            kind="sortie",
            boss="Tyl Regor",
            faction="Grineer",
            reward="赤毒 · 600",
            tone="gold",
            expiry=datetime(2026, 12, 9, 20, 0, tzinfo=timezone.utc),
            remaining="2 小时 15 分钟",
            tasks=[
                _claude_operation_task(3, "防御", modifier="敌人护盾增强"),
                _claude_operation_task(1, "歼灭"),
                _claude_operation_task(2, "间谍", node="雅兰达中继站"),
            ],
        ),
    )

    html = renderer.environment.get_template("sortie/claude.html").render(
        **renderer.template_context(card)
    )

    assert "Tyl Regor" in html
    assert "Grineer" in html
    assert "赤毒 · 600" in html
    assert "operation-reward--gold" in html
    assert "2 小时 15 分钟" in html
    assert "刷新" in html
    assert html.index("歼灭") < html.index("间谍") < html.index("防御")
    assert "敌人护盾增强" in html
    assert "雅兰达中继站" in html
    assert "operation-task__field--modifier" not in html.split("歼灭", 1)[1].split("间谍", 1)[0]
    assert "数据暂未更新" in html
    assert "By. Aameow" not in html


def test_claude_archon_template_renders_blue_shard_and_optional_modifiers():
    renderer = CardRenderer()
    card = Card(
        title="执刑官猎杀",
        source="fixture",
        operation_board=OperationBoard(
            kind="archon",
            boss="Nira",
            faction="Sentient",
            reward="蓝色执刑官碎片",
            tone="blue",
            remaining="5 天",
            tasks=[
                _claude_operation_task(1, "破坏", modifier="敌人护甲增强"),
                _claude_operation_task(2, "生存"),
                _claude_operation_task(3, "挖掘", planet="地球"),
            ],
        ),
    )

    html = renderer.environment.get_template("archon/claude.html").render(
        **renderer.template_context(card)
    )

    assert "执刑官猎杀" in html
    assert "WEEKLY ARCHON HUNT" not in html
    assert "Nira" in html and "Sentient" in html
    assert "蓝色执刑官碎片" in html
    assert "operation-reward--blue" in html
    assert "5 天" in html
    assert "敌人护甲增强" in html
    assert html.count('class="operation-task__field operation-task__field--modifier"') == 1
    assert "挖掘" in html and "地球" in html


def test_claude_invasions_template_uses_split_custom_progress_and_rewards():
    renderer = CardRenderer()
    invasions = [
        InvasionDisplay(
            node=f"节点 {index}",
            planet="土星",
            mission_type="" if index == 0 else "生存",
            attacker="Infested" if index == 0 else "Corpus",
            defender="Grineer",
            attacker_percent=72.5 if index == 0 else 50.5,
            defender_percent=27.5 if index == 0 else 49.5,
            attacker_rewards=["感染者资源"] if index == 0 else ["Forma 蓝图"],
            defender_rewards=[] if index == 0 else ["Orokin 电池"],
            infestation=index == 0,
        )
        for index in range(7)
    ]
    card = Card(
        title="入侵",
        source="fixture",
        stale=True,
        page_number=2,
        total_pages=3,
        operation_board=OperationBoard(kind="invasions", invasions=invasions),
    )

    html = renderer.environment.get_template("invasions/claude.html").render(
        **renderer.template_context(card)
    )

    assert "ACTIVE CONFLICTS" not in html
    assert "7" in html and "项进行中" in html
    assert 'class="invasion-columns invasion-columns--two"' in html
    assert html.count('<article class="invasion-card">') == 7
    assert html.count('<div class="invasion-progress"') == 7
    assert "<progress" not in html
    assert "width: 72.5%" in html and "width: 27.5%" in html
    assert "进攻方 72.5%，防守方 27.5%" in html
    assert "节点 0" in html and "土星" in html
    assert "暂缺" in html
    assert "感染入侵" in html
    assert "感染者资源" in html
    assert "无防守方奖励" in html
    assert "Forma 蓝图" in html and "Orokin 电池" in html
    assert "2 / 3 页" in html
    assert "数据暂未更新" in html


@pytest.mark.parametrize(
    ("template", "kind", "empty_text"),
    [
        ("sortie/claude.html", "sortie", "当前暂无突击任务"),
        ("archon/claude.html", "archon", "当前暂无执刑官猎杀任务"),
        ("invasions/claude.html", "invasions", "当前暂无入侵任务"),
    ],
)
def test_claude_operation_templates_render_empty_states_and_shared_styles(
    template: str, kind: str, empty_text: str
):
    renderer = CardRenderer()
    card = Card(
        title="任务",
        source="fixture",
        operation_board=OperationBoard(kind=kind),
    )
    source, _, _ = renderer.environment.loader.get_source(renderer.environment, template)
    html = renderer.environment.get_template(template).render(**renderer.template_context(card))

    assert empty_text in html
    assert "{% include 'shared/base.css' %}" in source
    assert "{% include 'shared/features/operations-claude.css' %}" in source
    renderer.environment.get_template("shared/operations_claude.html")
    renderer.environment.get_template("shared/features/operations-claude.css")


def test_claude_invasions_template_keeps_single_column_for_short_lists():
    renderer = CardRenderer()
    card = Card(
        title="入侵",
        source="fixture",
        operation_board=OperationBoard(
            kind="invasions",
            invasions=[
                InvasionDisplay(
                    node="节点 A",
                    planet="地球",
                    mission_type="歼灭",
                    attacker="Corpus",
                    defender="Grineer",
                    attacker_percent=40,
                    defender_percent=60,
                ),
                InvasionDisplay(
                    node="节点 B",
                    planet="火星",
                    mission_type="防御",
                    attacker="Corpus",
                    defender="Grineer",
                    attacker_percent=60,
                    defender_percent=40,
                ),
            ],
        ),
    )

    html = renderer.environment.get_template("invasions/claude.html").render(
        **renderer.template_context(card)
    )

    assert 'class="invasion-columns"' in html
    assert 'class="invasion-columns invasion-columns--two"' not in html
    assert html.count('<article class="invasion-card">') == 2


def test_claude_relics_template_renders_dynamic_chance_columns_and_prices():
    renderer = CardRenderer()
    card = Card(
        title="Lith A1",
        source="fixture",
        stale=True,
        relic_board=RelicBoard(
            name="Lith A1",
            vaulted=True,
            rewards=[
                RelicReward(
                    ref="item-1",
                    name="Forma 蓝图",
                    slug="forma-blueprint",
                    quantity=2,
                    chances=[25.33, 23.0, None, 2.0, 0.5],
                    price=12.50,
                ),
                RelicReward(
                    ref="item-2",
                    name="稀有部件",
                    slug="rare-part",
                    chances=[2.0, 4.5, 6.0, 10.0],
                    price=None,
                    price_status="不可交易",
                ),
            ],
        ),
    )

    html = renderer.environment.get_template("relics/claude.html").render(
        **renderer.template_context(card)
    )

    assert "Lith A1" in html
    assert "已入库" in html
    assert "完整" in html and "优良" in html and "无瑕" in html and "辉耀" in html
    assert "档位 5" in html
    assert "25.33%" in html
    assert "23%" in html
    assert "—" in html
    assert "12.5" in html and "白金" in html
    assert "不可交易" in html
    assert "×2" in html
    assert 'data-ref="item-1"' in html
    assert 'data-slug="forma-blueprint"' in html
    assert "数据暂未更新" in html
    assert "By. Aameow" not in html


def test_claude_relics_template_renders_unvaulted_and_empty_rewards():
    renderer = CardRenderer()
    card = Card(
        title="Meso B7",
        source="fixture",
        relic_board=RelicBoard(name="Meso B7", vaulted=False, rewards=[]),
    )

    html = renderer.environment.get_template("relics/claude.html").render(
        **renderer.template_context(card)
    )

    assert "Meso B7" in html
    assert "未入库" in html
    assert "暂无奖励数据" in html
    assert "RELIC REWARDS" not in html


def test_claude_parts_template_renders_three_column_rarity_and_vault_tags():
    renderer = CardRenderer()
    card = Card(
        title="部件查询",
        source="fixture",
        stale=True,
        parts_board=PartsBoard(
            parts=[
                PartRelics(
                    name="Prime 握柄",
                    quantity=2,
                    relics=[
                        RelicReference(name="Lith A1", rarity="common", vaulted=False),
                        RelicReference(name="Meso B7", rarity="uncommon", vaulted=True),
                        RelicReference(name="Neo C2", rarity="rare", vaulted=False),
                    ],
                ),
                PartRelics(name="Prime 机体", quantity=1, relics=[]),
            ],
        ),
    )

    html = renderer.environment.get_template("parts/claude.html").render(
        **renderer.template_context(card)
    )

    assert "种部件" in html
    assert "<strong>2 <small>" in html
    assert "Prime 握柄" in html and "×2" in html
    assert "Lith A1" in html and "Meso B7" in html and "Neo C2" in html
    assert "普通" in html and "罕见" in html and "稀有" in html
    assert "part-relic__rarity--common" in html
    assert "part-relic__rarity--uncommon" in html
    assert "part-relic__rarity--rare" in html
    assert "入库" in html
    assert "Prime 机体" in html and "无遗物掉落" in html
    assert "数据暂未更新" in html


def test_claude_parts_template_renders_empty_board():
    renderer = CardRenderer()
    card = Card(
        title="部件查询",
        source="fixture",
        parts_board=PartsBoard(parts=[]),
    )

    html = renderer.environment.get_template("parts/claude.html").render(
        **renderer.template_context(card)
    )

    assert "暂无部件数据" in html


def test_claude_relic_and_parts_templates_load_shared_styles_and_macros():
    renderer = CardRenderer()
    for template, macro in [
        ("relics/claude.html", "relic_board"),
        ("parts/claude.html", "parts_board"),
    ]:
        source, _, _ = renderer.environment.loader.get_source(renderer.environment, template)
        assert "{% include 'shared/base.css' %}" in source
        assert "{% include 'shared/features/relics-claude.css' %}" in source
        assert hasattr(
            renderer.environment.get_template("shared/relics_claude.html").module,
            macro,
        )
    renderer.environment.get_template("shared/features/relics-claude.css")


async def test_theme_switch_keeps_cache_and_inflight_pages_isolated(monkeypatch):
    import asyncio

    import nonebot_plugin_htmlrender

    started = asyncio.Event()
    release = asyncio.Event()
    calls = []

    async def render(document, **kwargs):
        theme = next(
            name
            for name in ("relay", "lacuna", "slice")
            if f'<html lang="zh-CN" data-theme="{name}">' in document
        )
        calls.append(theme)
        if len(calls) == 1:
            started.set()
            await release.wait()
        return theme.encode()

    monkeypatch.setattr(nonebot_plugin_htmlrender, "render_html", render)
    renderer = CardRenderer()
    card = Card(
        title="长列表",
        source="fixture",
        sections=[Section(title="任务", rows=[[str(i)] for i in range(40)])],
    )
    pages = len(paginate(card))
    assert pages > 1
    task = asyncio.create_task(renderer.render(card))
    try:
        await asyncio.wait_for(started.wait(), timeout=5)
        renderer.theme = "relay"
        release.set()
        assert await task == [b"lacuna"] * pages
        assert await renderer.render(card) == [b"relay"] * pages
        renderer.theme = "lacuna"
        assert await renderer.render(card) == [b"lacuna"] * pages
        assert calls == ["lacuna"] * pages + ["relay"] * pages
    finally:
        release.set()
        await asyncio.gather(task, return_exceptions=True)
        await renderer.close()


@pytest.mark.parametrize("theme", ["lacuna", "relay", "slice"])
def test_riven_ranking_preview_has_compact_data_and_one_pagination(theme):
    card = get_preview_card("riven_ranking")
    assert len(card.sections[0].rows) == 10
    html = CardRenderer(theme=theme).html(card)
    assert f'<html lang="zh-CN" data-theme="{theme}">' in html
    assert "PC 周成交 · 白金" in html
    for label in ("排名", "武器", "中位价↓", "均价", "热度（相对）", "陶瓷匕首", "650"):
        assert label in html
    assert html.count("1 / 12 页") == 1
    assert html.count("未洗紫卡中位价排行</h1>") == 1
    assert "挂单快照" not in html and "非已成交价格" not in html
