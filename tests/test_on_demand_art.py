"""Cold, timed-out, failed and restarted public item thumbnails share one fetch pipeline."""

import asyncio
import io
from types import SimpleNamespace

import httpx
from PIL import Image

from nonebot_plugin_aawarframe.infrastructure.images import ItemImages
from nonebot_plugin_aawarframe.models.common import Card, Section
from nonebot_plugin_aawarframe.rendering.renderer import CardRenderer
from nonebot_plugin_aawarframe.rendering.reward_art import (
    RewardArtwork,
    starter_images,
    weekly_images,
)

REF = "/Lotus/Weapons/Grineer/GrineerPistol/GrnScopedPistolPlayer"


def fixture():
    binary = io.BytesIO()
    Image.new("RGB", (45, 30), "#99aadd").save(binary, format="PNG")
    obj = SimpleNamespace(id=REF, metadata={"imageName": "Seer.png"}, names={"en": "Seer"})
    grq = SimpleNamespace(
        art_revision="test", get=lambda domain, ref, *args: obj if ref == REF else None
    )
    card = Card(
        title="轮换",
        source="test",
        vendor_kind="tenet_exchange",
        art_keys={"预言者": REF},
        sections=[
            Section(
                title="",
                columns=["武器", "元素", "加成", "价格"],
                rows=[["预言者", "冲击", "42%", "40"]],
            )
        ],
    )
    return grq, card, binary.getvalue()


async def test_nonpreset_downloads_once_renders_and_survives_restart_offline(tmp_path):
    grq, card, payload = fixture()
    assert "Seer.png" not in starter_images() and "Seer" not in weekly_images()
    hits = []

    class HTTP:
        async def get_response(self, url):
            hits.append(url)
            await asyncio.sleep(0.01)
            return httpx.Response(200, headers={"content-type": "image/png"}, content=payload)

    images = ItemImages(HTTP(), tmp_path / "raw")
    art = RewardArtwork(grq, images, tmp_path / "thumbs")
    results = await asyncio.gather(*(art.collect(card) for _ in range(12)))
    assert len(hits) == 1 and len(list((tmp_path / "thumbs").glob("*.webp"))) == 1
    assert all(r == results[0] and not r.incomplete for r in results)
    actual = results[0]["预言者"]
    assert actual in CardRenderer().html(card.model_copy(update={"artwork": results[0]}))
    await art.close()
    await images.close()

    class Offline:
        async def get(self, *_):
            raise AssertionError("disk hit must not access the originals or network")

    art = RewardArtwork(grq, Offline(), tmp_path / "thumbs")
    assert (await art.collect(card))["预言者"] == actual
    await art.close()


async def test_slow_fetch_outlives_callers_and_completes_atomically(tmp_path):
    grq, card, payload = fixture()
    started, release = asyncio.Event(), asyncio.Event()

    class Slow:
        calls = 0

        async def get_response(self, url):
            self.calls += 1
            started.set()
            await release.wait()
            return httpx.Response(200, headers={"content-type": "image/png"}, content=payload)

    http = Slow()
    images = ItemImages(http, tmp_path / "raw")
    art = RewardArtwork(grq, images, tmp_path / "thumbs", wait_seconds=0.3)
    first = asyncio.create_task(art.collect(card))
    await asyncio.wait_for(started.wait(), 3)
    second = asyncio.create_task(art.collect(card))
    one, two = await asyncio.gather(first, second)
    assert one.incomplete and two.incomplete and not one and not two and http.calls == 1
    release.set()
    await asyncio.gather(*list(art.assets.pending.values()))
    assert (await art.collect(card))["预言者"] and http.calls == 1
    await art.close()
    await images.close()


async def test_missing_file_backoff_does_not_block_available_mirror(tmp_path):
    grq, card, payload = fixture()

    class HTTP:
        calls = []

        async def get_response(self, url):
            self.calls.append(url)
            req = httpx.Request("GET", url)
            response = httpx.Response(
                404 if "cdn.warframestat.us" in url else 200,
                request=req,
                headers={"content-type": "image/png"},
                content=payload,
            )
            response.raise_for_status()
            return response

    http = HTTP()
    images = ItemImages(http, tmp_path / "raw")
    art = RewardArtwork(grq, images, tmp_path / "thumbs")
    assert (await art.collect(card))["预言者"]
    assert ["cdn.warframestat.us" in u for u in http.calls] == [True, False]
    assert await images.get(grq.get("Items", REF)) and len(http.calls) == 2
    await art.close()
    await images.close()
