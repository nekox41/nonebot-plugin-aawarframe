"""Prove UTC scheduling, bounded retries and clean lifecycle without QQ or live I/O."""

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from nonebot_plugin_aawarframe import bootstrap
from nonebot_plugin_aawarframe.models.common import Card, DataStatus
from nonebot_plugin_aawarframe.services import weekly_prewarm
from nonebot_plugin_aawarframe.services.weekly import week_bounds

MONDAY = datetime(2026, 12, 28, tzinfo=UTC)


class Clock:
    def __init__(self, now):
        self.value = now
        self.delays = []

    def now(self):
        return self.value

    async def sleep(self, seconds):
        assert seconds > 0
        self.delays.append(seconds)
        self.value += timedelta(seconds=seconds)


def public_card(feature, clock, *, ready=True, expiry=None):
    return Card(
        title=feature,
        source=feature,
        status=DataStatus.OK if ready else DataStatus.UNAVAILABLE,
        fetched_at=clock.now(),
        rotation_expiry=expiry or week_bounds(clock.now())[1],
    )


@pytest.fixture
def ready_projection(monkeypatch):
    # The classification/content contract is independently tested with actual
    # week cards. Here a fake permits deterministic scheduler failure injection.
    def classify(card, now):
        if card.status != DataStatus.OK or card.stale:
            return None
        return SimpleNamespace(feature=card.source, expiry=card.rotation_expiry, card=card)

    monkeypatch.setattr(weekly_prewarm, "classify", classify)


def test_allowlist_contains_only_global_weeklies():
    assert set(weekly_prewarm.FEATURES) == {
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
    assert weekly_prewarm.FEATURES[0] == "weekly_report"
    assert not (
        {"tenet_exchange", "coda_exchange", "nightwave", "wiki", "subscribe"}
        & set(weekly_prewarm.FEATURES)
    )


async def test_only_incomplete_or_failed_cache_entries_retry(monkeypatch, ready_projection):
    monkeypatch.setattr(weekly_prewarm, "FEATURES", ("weekly_report", "deep", "temporal"))
    clock = Clock(MONDAY + timedelta(hours=8))
    counts = {}
    rendered = []

    async def query(feature):
        counts[feature] = counts.get(feature, 0) + 1
        if feature == "temporal" and counts[feature] == 1:
            raise ConnectionError("upstream temporarily unavailable")
        return public_card(feature, clock, ready=feature != "deep" or counts[feature] > 1)

    async def prewarm(card, *, theme):
        rendered.append((card.source, theme))
        # Data complete, but slow/missing asset means no final persistent JPEG.
        return card.source != "temporal" or counts["temporal"] > 2

    job = weekly_prewarm.WeeklyPrewarm(
        query, prewarm, lambda: "lacuna", now=clock.now, sleep=clock.sleep
    )
    await job.warm_week(*week_bounds(clock.now()), ("relay",))
    assert counts == {"weekly_report": 1, "deep": 2, "temporal": 3}
    assert rendered == [
        ("weekly_report", "relay"),
        ("deep", "relay"),
        ("temporal", "relay"),
        ("temporal", "relay"),
    ]
    assert clock.delays == [120, 240]


async def test_cached_result_success_does_not_requery_until_next_week(
    monkeypatch, ready_projection
):
    monkeypatch.setattr(weekly_prewarm, "FEATURES", ("deep",))
    clock = Clock(MONDAY)
    observed = []

    async def query(feature):
        observed.append(("query", clock.now()))
        # Terminate the deterministic infinite scheduler on its next week.
        if len(observed) > 2:
            raise asyncio.CancelledError
        return public_card(feature, clock)

    async def prewarm(card, *, theme):
        observed.append(("cache-hit", clock.now()))
        assert theme == "slice"
        return True

    job = weekly_prewarm.WeeklyPrewarm(
        query, prewarm, lambda: "slice", now=clock.now, sleep=clock.sleep
    )
    with pytest.raises(asyncio.CancelledError):
        await job.run()
    grace = timedelta(seconds=weekly_prewarm.RESET_GRACE_SECONDS)
    assert observed == [
        ("query", MONDAY + grace),
        ("cache-hit", MONDAY + grace),
        ("query", MONDAY + timedelta(days=7) + grace),
    ]
    assert max(clock.delays) <= weekly_prewarm.CLOCK_RECHECK_SECONDS


@pytest.mark.parametrize("failure", ["partial", "timeout", "no-persist"])
async def test_retry_budget_is_finite(monkeypatch, ready_projection, failure):
    monkeypatch.setattr(weekly_prewarm, "FEATURES", ("deep",))
    monkeypatch.setattr(weekly_prewarm, "ATTEMPT_TIMEOUT", 0.01)
    clock = Clock(MONDAY + timedelta(hours=8))
    attempts = 0
    renders = 0

    async def query(feature):
        nonlocal attempts
        attempts += 1
        if failure == "timeout":
            await asyncio.sleep(30)
        return public_card(feature, clock, ready=failure != "partial")

    async def render(card, *, theme):
        nonlocal renders
        renders += 1
        return False

    job = weekly_prewarm.WeeklyPrewarm(
        query, render, lambda: "lacuna", now=clock.now, sleep=clock.sleep
    )
    await job.warm_week(*week_bounds(clock.now()), ("lacuna",))
    maximum = 1 + len(weekly_prewarm.RETRY_DELAYS)
    assert attempts == maximum
    assert renders == (maximum if failure == "no-persist" else 0)
    # The largest delay may be split for wall-clock drift rechecks.
    assert sum(clock.delays) == sum(weekly_prewarm.RETRY_DELAYS)


async def test_cross_week_in_flight_never_renders_previous_result(monkeypatch, ready_projection):
    monkeypatch.setattr(weekly_prewarm, "FEATURES", ("deep", "temporal"))
    end = MONDAY + timedelta(days=7)
    clock = Clock(end - timedelta(seconds=1))
    requested = []

    async def query(feature):
        requested.append(feature)
        old_card = public_card(feature, clock)
        clock.value = end
        return old_card

    renderer = AsyncMock(return_value=True)
    job = weekly_prewarm.WeeklyPrewarm(
        query, renderer, lambda: "lacuna", now=clock.now, sleep=clock.sleep
    )
    await job.warm_week(MONDAY, end, ("lacuna",))
    assert requested == ["deep"]
    renderer.assert_not_awaited()


async def test_stale_wrong_feature_or_expiry_never_renders(ready_projection):
    clock = Clock(MONDAY + timedelta(hours=8))
    start, end = week_bounds(clock.now())
    renderer = AsyncMock(return_value=True)
    query = AsyncMock()
    job = weekly_prewarm.WeeklyPrewarm(
        query, renderer, lambda: "lacuna", now=clock.now, sleep=clock.sleep
    )
    bad_cards = [
        public_card("deep", clock, expiry=start),
        public_card("temporal", clock),
        public_card("deep", clock).model_copy(update={"stale": True}),
    ]
    for card in bad_cards:
        query.return_value = card
        assert not await job.prepare("deep", start, end, "lacuna")
    assert not await job.prepare("tenet_exchange", start, end, "lacuna")
    assert query.await_count == len(bad_cards)
    renderer.assert_not_awaited()


async def test_repeated_start_single_task_and_clean_cancellation(monkeypatch, ready_projection):
    monkeypatch.setattr(weekly_prewarm, "FEATURES", ("deep",))
    clock = Clock(MONDAY + timedelta(hours=8))
    began, canceled = asyncio.Event(), asyncio.Event()

    async def query(feature):
        began.set()
        try:
            await asyncio.Event().wait()
        finally:
            canceled.set()

    renderer = AsyncMock()
    job = weekly_prewarm.WeeklyPrewarm(
        query, renderer, lambda: "lacuna", now=clock.now, sleep=clock.sleep
    )
    job.start()
    original = job.task
    assert original is not None and not original.done()
    job.start()
    assert job.task is original
    await asyncio.wait_for(began.wait(), timeout=1)
    await job.close()
    await job.close()
    assert original.cancelled() and job.task is None
    assert canceled.is_set()
    renderer.assert_not_awaited()


async def test_runtime_routes_queries_and_owns_scheduler_lifecycle(monkeypatch):
    order = []

    def close(label):
        async def finish():
            order.append(label)

        return SimpleNamespace(close=finish)

    rt = object.__new__(bootstrap.Runtime)
    rt.weekly_report = close("weekly_report")
    rt.weekly_report.query = AsyncMock(return_value="report")
    rt.vendors = close("vendors")
    rt.vendors.query = AsyncMock(return_value="vendor")
    rt.world = SimpleNamespace(query=AsyncMock(return_value="world"))
    assert await rt._query_public_weekly("weekly_report") == "report"
    assert await rt._query_public_weekly("acrithis_shop") == "vendor"
    assert await rt._query_public_weekly("deep") == "world"
    rt.weekly_report.query.assert_awaited_once_with()
    rt.vendors.query.assert_awaited_once_with("acrithis_shop")
    rt.world.query.assert_awaited_once_with("deep")

    rt.weekly_prewarm = close("prewarm")
    rt.weekly_prewarm.start = Mock()
    rt.subscriptions = close("subscriptions")
    rt.subscriptions.start = Mock()
    rt.riven_task = None
    rt.riven_provider = SimpleNamespace(run_daily=AsyncMock())
    rt.ocr = close("ocr")
    for field in (
        "wiki",
        "wiki_provider",
        "wiki_http",
        "renderer",
        "world_provider",
        "market_provider",
        "riven_market_provider",
        "reward_art",
        "images",
        "http",
    ):
        setattr(rt, field, close(field))
    rt.grq = SimpleNamespace(close=Mock())
    monkeypatch.setattr(bootstrap, "get_driver", Mock())
    monkeypatch.setattr(bootstrap, "register_webui", Mock())
    monkeypatch.setattr(bootstrap, "configure_grq", Mock())
    await rt.start()
    rt.weekly_prewarm.start.assert_called_once_with()
    await rt.close()
    assert order[0] == "prewarm"
    assert order.index("prewarm") < order.index("renderer") < order.index("http")


async def test_disabled_start_and_runtime_enable_disable_without_overlap(
    monkeypatch, ready_projection
):
    monkeypatch.setattr(weekly_prewarm, "FEATURES", ("deep",))
    clock = Clock(MONDAY + timedelta(hours=8))
    entered = asyncio.Event()
    canceled = asyncio.Event()

    async def query(feature):
        entered.set()
        try:
            await asyncio.Event().wait()
        finally:
            canceled.set()

    renderer = AsyncMock()
    job = weekly_prewarm.WeeklyPrewarm(
        query, renderer, lambda: "lacuna", now=clock.now, enabled=False
    )
    job.start()
    assert job.task is None and not entered.is_set()
    job.configure(enabled=True, themes=())
    first = job.task
    await asyncio.wait_for(entered.wait(), 1)
    job.configure(enabled=False, themes=())
    job.configure(enabled=True, themes=("relay",))
    # A replacement must not run until the cancelled task has unwound.
    assert job.task is first
    await asyncio.wait_for(canceled.wait(), 1)
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert first.cancelled()
    assert job.task is not first
    await job.close()
    renderer.assert_not_awaited()


async def test_multiple_themes_serial_and_settings_change_only_prepares_new_themes(
    monkeypatch, ready_projection
):
    monkeypatch.setattr(weekly_prewarm, "FEATURES", ("deep", "temporal"))
    now = MONDAY + timedelta(hours=8)
    theme = ["lacuna"]
    calls = []
    active = 0

    async def query(feature):
        return public_card(feature, SimpleNamespace(now=lambda: now))

    async def render(card, *, theme):
        nonlocal active
        active += 1
        assert active == 1
        try:
            calls.append((theme, card.source))
            await asyncio.sleep(0)
            return True
        finally:
            active -= 1

    async def wait_for_count(n):
        async with asyncio.timeout(1):
            while len(calls) < n or active:
                await asyncio.sleep(0)

    job = weekly_prewarm.WeeklyPrewarm(query, render, lambda: theme[0], now=lambda: now)
    job.start()
    try:
        await wait_for_count(2)
        theme[0] = "relay"
        job.configure(enabled=True, themes=())
        await wait_for_count(4)
        job.configure(enabled=True, themes=("relay", "slice", "lacuna", "relay"))
        await wait_for_count(6)
        assert calls == [
            ("lacuna", "deep"),
            ("lacuna", "temporal"),
            ("relay", "deep"),
            ("relay", "temporal"),
            ("slice", "deep"),
            ("slice", "temporal"),
        ]
        job.configure(enabled=True, themes=("relay", "slice", "lacuna"))
        await asyncio.sleep(0)
        assert len(calls) == 6
    finally:
        await job.close()


def test_prewarm_configuration_defaults_and_theme_validation():
    from pydantic import ValidationError

    from nonebot_plugin_aawarframe.config import Config, RuntimeConfig

    existing = RuntimeConfig.model_validate({"aawarframe_http_timeout": 18})
    assert existing.aawarframe_weekly_prewarm_enabled is True
    assert existing.aawarframe_weekly_prewarm_themes == []
    configured = RuntimeConfig.from_legacy(
        Config(
            aawarframe_weekly_prewarm_enabled=False,
            aawarframe_weekly_prewarm_themes=["slice", "relay", "slice"],
        )
    )
    assert configured.persisted()["aawarframe_weekly_prewarm_enabled"] is False
    assert configured.persisted()["aawarframe_weekly_prewarm_themes"] == ["slice", "relay"]
    with pytest.raises(ValidationError):
        RuntimeConfig(aawarframe_weekly_prewarm_themes=["other"])


async def test_webui_save_disable_empty_themes_validate_and_reset():
    import httpx

    from nonebot_plugin_aawarframe.admin.server import create_app
    from nonebot_plugin_aawarframe.config import RuntimeConfig

    store = {}

    def write(key, value, revision):
        assert key == "app_config"
        assert revision == store.get("revision", 0)
        store["config"] = value
        store["revision"] = revision + 1
        return store["revision"]

    rt = SimpleNamespace(
        config=RuntimeConfig(aawarframe_http_timeout=19),
        config_revision=0,
        grq=SimpleNamespace(read_setting=lambda *_: (None, 0), write_setting=write),
        apply_runtime_config=Mock(),
    )
    transport = httpx.ASGITransport(app=create_app(rt))
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
        initial = (await client.get("/api/config")).json()
        assert initial["values"]["weekly_prewarm_enabled"] is True
        assert initial["values"]["weekly_prewarm_themes"] == []
        saved = await client.put(
            "/api/config",
            json={
                "revision": 0,
                "weekly_prewarm_enabled": False,
                "weekly_prewarm_themes": ["relay", "slice", "relay"],
            },
        )
        assert saved.status_code == 200 and saved.json()["restart_required"] == []
        assert store["config"]["aawarframe_weekly_prewarm_enabled"] is False
        assert store["config"]["aawarframe_weekly_prewarm_themes"] == ["relay", "slice"]
        assert rt.apply_runtime_config.call_count == 1
        assert (
            await client.put("/api/config", json={"revision": 1, "weekly_prewarm_themes": []})
        ).status_code == 200
        assert not store["config"]["aawarframe_weekly_prewarm_themes"]
        assert store["config"]["aawarframe_weekly_prewarm_enabled"] is False
        for payload in (
            {"weekly_prewarm_themes": ["no-theme"]},
            {"weekly_prewarm_themes": None},
            {"weekly_prewarm_enabled": None},
        ):
            response = await client.put("/api/config", json={"revision": 2, **payload})
            assert response.status_code == 422
        response = await client.post("/api/config/reset", json={"revision": 2, "group": "render"})
        assert response.status_code == 200
        assert store["config"]["aawarframe_weekly_prewarm_enabled"] is True
        assert store["config"]["aawarframe_weekly_prewarm_themes"] == []
        assert store["config"]["aawarframe_http_timeout"] == 19
        page = await client.get("/")
        assert 'name="weekly_prewarm_enabled"' in page.text
        assert page.text.count('name="weekly_prewarm_themes"') == 3


def report_card(clock, *, complete=False):
    from nonebot_plugin_aawarframe.models.common import Section

    now = clock.now()
    _, end = week_bounds(now)
    sections = [Section(title="执刑官猎杀", rows=[["琥珀执刑官源力石"]])]
    if not complete:
        sections.append(Section(title="沉沦之地", notes=["本周奖励暂缺。"]))
    return Card(
        title="始源星系周报",
        source="公开周报",
        weekly_report=True,
        fetched_at=now,
        rotation_expiry=end,
        render_cache_until=end if complete else now + timedelta(minutes=3),
        sections=sections,
    )


async def test_partial_public_report_can_warm_but_only_full_edition_completes(monkeypatch):
    monkeypatch.setattr(weekly_prewarm, "FEATURES", ("weekly_report",))
    clock = Clock(MONDAY + timedelta(hours=8))
    requested = []
    rendered = []

    async def query(feature):
        requested.append(feature)
        return report_card(clock, complete=len(requested) == 3)

    async def prewarm(card, *, theme):
        rendered.append((card.render_cache_until == card.rotation_expiry, theme))
        # Even a mistakenly True partial result must not stop the scheduler.
        return True

    job = weekly_prewarm.WeeklyPrewarm(
        query, prewarm, lambda: "lacuna", now=clock.now, sleep=clock.sleep
    )
    await job.warm_week(*week_bounds(clock.now()), ("lacuna",))
    assert requested == ["weekly_report"] * 3
    assert rendered == [(False, "lacuna"), (False, "lacuna"), (True, "lacuna")]
    assert clock.delays == [120, 240]
    assert job.completed == {("lacuna", "weekly_report")}


async def test_empty_stale_expired_and_private_partial_cards_are_never_prewarmed():
    from nonebot_plugin_aawarframe.models.common import (
        Section,
        SubscriptionKind,
        SubscriptionNotice,
    )

    clock = Clock(MONDAY + timedelta(hours=8))
    start, end = week_bounds(clock.now())
    card = report_card(clock)
    bad_cards = [
        card.model_copy(update={"rotation_expiry": start}),
        card.model_copy(update={"fetched_at": start - timedelta(days=1)}),
        card.model_copy(update={"stale": True}),
        card.model_copy(update={"status": DataStatus.PARSE_ERROR}),
        card.model_copy(update={"sections": [Section(title="暂缺", notes=["本周奖励暂缺。"])]}),
        card.model_copy(
            update={
                "subscription_notice": SubscriptionNotice(
                    kind=SubscriptionKind.CETUS_NIGHT,
                    event_at=clock.now(),
                )
            }
        ),
    ]
    renderer = AsyncMock(return_value=True)
    query = AsyncMock()
    job = weekly_prewarm.WeeklyPrewarm(
        query, renderer, lambda: "lacuna", now=clock.now, sleep=clock.sleep
    )
    for invalid in bad_cards:
        query.return_value = invalid
        assert not await job.prepare("weekly_report", start, end, "lacuna")
    query.return_value = card
    assert not await job.prepare("archon", start, end, "lacuna")
    renderer.assert_not_awaited()
