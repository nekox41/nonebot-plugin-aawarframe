import asyncio
import io
from datetime import UTC, datetime, timedelta

from PIL import Image

from nonebot_plugin_aawarframe.models.common import Card, Section
from nonebot_plugin_aawarframe.rendering.renderer import CardRenderer
from nonebot_plugin_aawarframe.services.weekly import week_bounds
from nonebot_plugin_aawarframe.services.weekly_report import WeeklyReport


def sample(now, title="report", complete=True):
    _, end = week_bounds(now)
    return Card(
        title=title,
        source="real",
        weekly_report=True,
        sections=[Section(title="执刑官猎杀", rows=[["碎片"]])],
        fetched_at=now,
        rotation_expiry=end,
        render_cache_until=end if complete else now + timedelta(minutes=3),
    )


async def test_repeated_and_parallel_queries_persist_and_revalidate(monkeypatch, tmp_path):
    clock = [datetime(2026, 12, 28, 1, tzinfo=UTC)]
    calls = []

    async def query(self):
        calls.append(1)
        await asyncio.sleep(0.01)
        return sample(clock[0])

    monkeypatch.setattr(WeeklyReport, "_query", query)

    def service():
        return WeeklyReport(None, None, now=lambda: clock[0], directory=tmp_path)

    first = service()
    cards = await asyncio.gather(*(first.query() for _ in range(8)))
    assert len(calls) == 1 and all(x.rotation_expiry == cards[0].rotation_expiry for x in cards)
    await first.close()
    second = service()
    assert (await second.query()).fetched_at == clock[0] and len(calls) == 1
    # Re-read same source only after a correction window (and never serve a prior week).
    await second.close()
    clock[0] += timedelta(hours=7)
    third = service()
    await third.query()
    assert len(calls) == 2
    clock[0] = datetime(2027, 1, 4, 0, tzinfo=UTC)
    assert (await third.query()).rotation_expiry == datetime(2027, 1, 11, tzinfo=UTC)
    assert len(calls) == 3
    await third.close()


async def test_partial_sources_never_written_as_complete(monkeypatch, tmp_path):
    now = datetime(2026, 12, 28, 1, tzinfo=UTC)

    async def partial(self):
        return sample(now, complete=False)

    monkeypatch.setattr(WeeklyReport, "_query", partial)
    s = WeeklyReport(None, None, now=lambda: now, directory=tmp_path)
    c = await s.query()
    assert c.render_cache_until - now == timedelta(minutes=3)
    assert not (tmp_path / "edition.json").exists()
    await s.close()


async def test_real_jpeg_cache_per_theme_content_reset_and_nonweekly(monkeypatch, tmp_path):
    import nonebot_plugin_htmlrender

    now = [datetime(2026, 12, 28, 1, tzinfo=UTC)]
    renders = []

    async def capture(doc, **kwargs):
        renders.append(kwargs["width"])
        buf = io.BytesIO()
        Image.new("RGB", (kwargs["width"], 64), "#aa96a0").save(buf, "JPEG")
        await asyncio.sleep(0.01)
        return buf.getvalue()

    monkeypatch.setattr(nonebot_plugin_htmlrender, "render_html", capture)

    def renderer():
        return CardRenderer(weekly_cache_dir=tmp_path, now_provider=lambda: now[0])

    r = renderer()
    c = sample(now[0])
    await asyncio.gather(*(r.render(c) for _ in range(9)))
    assert renders == [1800]
    now[0] += timedelta(hours=8)
    # Same meaningful data but a more recent source verification cannot trigger a render.
    await r.render(sample(now[0]))
    assert renders == [1800]
    for theme in ("relay", "slice"):
        r.theme = theme
        await r.render(c)
    assert len(renders) == 3 and len(list(tmp_path.glob("*.jpg"))) == 3
    await r.close()
    r = renderer()
    await r.render(c)
    assert len(renders) == 3
    # Bad bytes must not count as a disk hit.
    next(tmp_path.glob("*-lacuna-*.jpg")).write_bytes(b"broken")
    await r.close()
    r = renderer()
    await r.render(c)
    assert len(renders) == 4
    await r.render(sample(now[0], title="corrected"))
    assert len(renders) == 5
    assert len(list(tmp_path.glob("*-lacuna-*.jpg"))) == 1
    await r.render(sample(now[0], title="pending", complete=False))
    assert len(list(tmp_path.glob("*-lacuna-*.jpg"))) == 1
    now[0] = datetime(2027, 1, 4, tzinfo=UTC)
    await r.render(sample(now[0]))
    assert len(list(tmp_path.glob("*.jpg"))) == 1
    await r.render(Card(title="other", source="test"))
    assert renders[-1] == 1200
    await r.close()


async def test_partial_art_is_not_pinned(monkeypatch, tmp_path):
    import nonebot_plugin_htmlrender

    async def capture(doc, **kwargs):
        buf = io.BytesIO()
        Image.new("RGB", (1800, 64)).save(buf, "JPEG")
        return buf.getvalue()

    monkeypatch.setattr(nonebot_plugin_htmlrender, "render_html", capture)

    class Missing:
        async def collect(self, card):
            return {}

    now = datetime(2026, 12, 28, 1, tzinfo=UTC)
    r = CardRenderer(artwork=Missing(), now_provider=lambda: now, weekly_cache_dir=tmp_path)
    c = sample(now)
    c.art_keys = {"碎片": "Amber Archon Shard"}
    await r.render(c)
    assert not list(tmp_path.glob("*.jpg"))
    await r.close()


async def test_dispatch_crosses_reset_while_chromium_was_rendering(monkeypatch):
    from types import SimpleNamespace

    from nonebot_plugin_aawarframe.commands import router

    seen = []
    clock = [datetime(2027, 1, 3, 23, 59, 59, tzinfo=UTC)]

    class Service:
        def now(self):
            return clock[0]

        async def query(self):
            seen.append(clock[0])
            return sample(clock[0])

    async def response(card, runtime):
        clock[0] = datetime(2027, 1, 4, 0, 0, 2, tzinfo=UTC)
        return card.rotation_expiry

    monkeypatch.setattr(router, "get_runtime", lambda: SimpleNamespace(weekly_report=Service()))
    monkeypatch.setattr(router, "response", response)
    assert await router.dispatch("weekly_report") == datetime(2027, 1, 11, tzinfo=UTC)
    assert len(seen) == 2


async def test_partial_global_edition_is_prewarmed_briefly_but_not_persisted(monkeypatch, tmp_path):
    import nonebot_plugin_htmlrender

    calls = []

    async def capture(doc, **kwargs):
        calls.append((doc, kwargs["width"]))
        b = io.BytesIO()
        Image.new("RGB", (1800, 64)).save(b, "JPEG")
        return b.getvalue()

    monkeypatch.setattr(nonebot_plugin_htmlrender, "render_html", capture)
    now = datetime(2026, 12, 28, 1, tzinfo=UTC)
    card = sample(now, complete=False)
    renderer = CardRenderer(weekly_cache_dir=tmp_path, now_provider=lambda: now)
    assert not await renderer.prewarm(card, theme="slice")
    assert len(calls) == 1 and not list(tmp_path.glob("*.jpg"))
    assert await renderer.render(card, theme="slice")
    assert len(calls) == 1 and renderer.theme == "lacuna"
    assert not await renderer.prewarm(card.model_copy(update={"sections": []}), theme="slice")
    assert len(calls) == 1
    await renderer.close()
