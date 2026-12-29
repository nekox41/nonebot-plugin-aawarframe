import asyncio
import io
import json
from types import SimpleNamespace

import httpx
from PIL import Image

from nonebot_plugin_aawarframe.infrastructure.images import ItemImages
from nonebot_plugin_aawarframe.infrastructure.static_art import PublicArtDisk, public_asset
from nonebot_plugin_aawarframe.providers.market import MarketProvider


def png():
    b = io.BytesIO()
    Image.new("RGB", (4, 4), "#8238ef").save(b, "PNG")
    return b.getvalue()


async def test_static_art_shared_get_restart_revision_and_no_private_url(tmp_path):
    hits = []

    class Http:
        async def get_response(self, url):
            hits.append(url)
            await asyncio.sleep(0.005)
            return httpx.Response(200, headers={"content-type": "image/png"}, content=png())

    item = SimpleNamespace(id="item-a", metadata={"imageName": "Item.png"})
    one = ItemImages(Http(), tmp_path, revision="1")
    got = await asyncio.gather(*(one.get(item) for _ in range(12)))
    assert len(set(got)) == 1 and len(hits) == 1
    await one.close()
    two = ItemImages(Http(), tmp_path, revision="1")
    assert await two.get(item) == got[0] and len(hits) == 1
    await two.close()
    three = ItemImages(Http(), tmp_path, revision="2")
    assert await three.get(item) == got[0] and len(hits) == 2
    assert not public_asset("https://warframe.market/static/assets/one.png?token=secret")
    assert not public_asset("https://unused.example/assets/img.png")
    await three.close()


def test_bad_static_asset_bytes_cannot_poison_cache(tmp_path):
    store = PublicArtDisk(tmp_path)
    store.save("hash", b"not a real jpeg", "image/jpeg")
    assert not store.read("hash")
    store.save("hash", png(), "image/png")
    assert store.read("hash").startswith("data:image/png;base64,")


async def test_market_details_persist_only_public_static_fields_and_are_versioned(tmp_path):
    trace = []

    class Http:
        async def get_json(self, url, **kwargs):
            trace.append(url)
            return {
                "data": {
                    "id": "1",
                    "slug": "forma",
                    "orders": [{"seller": "DO_NOT_SAVE"}],
                    "i18n": {
                        "zh-hans": {
                            "name": "Forma",
                            "icon": "/static/assets/a.png",
                            "token": "DO_NOT_SAVE",
                        }
                    },
                }
            }

    a = MarketProvider(Http(), tmp_path)
    a.item_collection_revision = "A"
    assert (await a.item("forma")).data.name() == "Forma"
    await a.close()
    path = next((tmp_path / "market-public-details").glob("*.json"))
    payload = json.loads(path.read_bytes())
    assert "DO_NOT_SAVE" not in str(payload) and "orders" not in str(payload)
    b = MarketProvider(Http(), tmp_path)
    b.item_collection_revision = "A"
    assert (await b.item("forma")).data.name() == "Forma" and len(trace) == 1
    b.item_collection_revision = "B"
    await b.item("forma")
    assert len(trace) == 2
    await b.close()


def test_static_fragments_reuse_never_include_public_orders_or_user_state():
    from datetime import timedelta

    from nonebot_plugin_aawarframe.rendering.preview_data import get_preview_card
    from nonebot_plugin_aawarframe.rendering.renderer import CardRenderer

    r = CardRenderer()
    c = get_preview_card("market")
    ctx = r.template_context(c)
    who = c.market_board.sell[0].user.name
    m = ctx["market_identity"]
    assert who not in m.mast and who not in m.context
    c2 = c.model_copy(deep=True)
    c2.market_board.sell[0].platinum += 99
    c2.fetched_at += timedelta(minutes=2)
    assert r.template_context(c2)["market_identity"] is m
    r.asset_fingerprint = "x"

    def key(x):
        return r._cache_key(x, 1, 1, x.fetched_at, "lacuna")

    assert key(c) != key(c2)
    c2.market_board.sell[0].platinum -= 99
    assert key(c) == key(c2)
    assert r.template_context(c, theme="relay")["market_identity"] is not m
