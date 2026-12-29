# Desc: 获取 Market 物品与 Top 订单，缓存物品图片。
# Date: 2026-11-14
# Author: Aameow

import asyncio
import hashlib
import json
import logging
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlencode, urljoin, urlsplit

from pydantic import TypeAdapter

from ..grq import get_grq
from ..infrastructure.atomic_file import write_atomic
from ..infrastructure.cache import AsyncTTLCache
from ..infrastructure.http import HttpClient
from ..infrastructure.images import ItemImages
from ..infrastructure.storage import read_json, write_json
from ..models.common import Snapshot, utcnow
from ..models.market import Item, MarketQuery, TopOrders
from ..models.trend import SaleRecord

logger = logging.getLogger(__name__)
MARKET_URL = "https://api.warframe.market/v2"
ITEMS = TypeAdapter(list[Item])
SALES = TypeAdapter(list[SaleRecord])


class MarketProvider:
    def __init__(self, http: HttpClient, cache_dir: Path, images=None):
        self.http = http
        self.catalog_path = cache_dir / "market-items.json"
        self.details_dir = cache_dir / "market-public-details"
        # Only public item metadata here. Orders remain in their own short-lived cache.
        self.item_collection_revision = None
        self.cache = AsyncTTLCache[Snapshot](60, 60, max_entries=256)
        self.orders_cache = AsyncTTLCache[Snapshot](300, 300)
        self.images = images or ItemImages(http)
        self.owns_images = images is None
        self.catalog_cache = AsyncTTLCache[Snapshot](3600, 86400)
        self.statistics_cache = AsyncTTLCache[Snapshot](172800, 172800, max_entries=64)

    async def request(
        self, path: str, *, platform: str = "pc", crossplay: bool = True, params: dict | None = None
    ):
        result = await self.http.get_json(
            MARKET_URL + path + ("?" + urlencode(params) if params else ""),
            market=True,
            headers={
                "Language": "zh-hans",
                "Platform": platform,
                "Crossplay": str(crossplay).lower(),
            },
        )
        if not isinstance(result, dict) or result.get("error") or result.get("data") is None:
            raise ValueError("Market 返回无效数据")
        return result["data"]

    async def catalog(self) -> Snapshot:
        async def load():
            persisted = await read_json(self.catalog_path)
            try:
                versions = await self.request("/versions")
                version = versions["collections"]["items"]
                if persisted and persisted.get("version") == version:
                    items = ITEMS.validate_python(persisted["items"])
                else:
                    items = ITEMS.validate_python(await self.request("/items"))
                if not items:
                    raise ValueError("Market 目录为空")
                self.item_collection_revision = str(version)
                result = Snapshot(data=items, source=MARKET_URL + "/items")
                await write_json(
                    self.catalog_path,
                    {
                        "version": version,
                        "items": [i.model_dump(by_alias=True) for i in items],
                        "fetched_at": result.fetched_at.isoformat(),
                    },
                )
                return result
            except Exception:
                if persisted:
                    try:
                        old = Snapshot(
                            data=ITEMS.validate_python(persisted["items"]),
                            source=MARKET_URL + "/items",
                            fetched_at=persisted["fetched_at"],
                            stale=True,
                        )
                        if old.data and timedelta(0) <= utcnow() - old.fetched_at <= timedelta(
                            days=1
                        ):
                            self.item_collection_revision = str(persisted.get("version") or "")
                            logger.warning("目录更新失败，使用本地缓存", exc_info=True)
                            return old
                    except (KeyError, ValueError, TypeError):
                        pass
                raise

        return await self.catalog_cache.get("zh-hans", load)

    async def item(self, slug: str) -> Snapshot:
        revision = self.item_collection_revision

        def stored(path):
            try:
                if not revision or not 0 < path.stat().st_size < 128000:
                    return None
                record = json.loads(path.read_bytes())
                if record["revision"] != revision:
                    return None
                value = Item.model_validate(record["item"])
                stamp = Snapshot(
                    data=value, source=MARKET_URL + "/item/" + slug, fetched_at=record["fetched_at"]
                )
                if value.slug == slug and timedelta(0) <= utcnow() - stamp.fetched_at < timedelta(
                    days=1
                ):
                    return stamp
            except (OSError, TypeError, ValueError, KeyError):
                return None

        def save(path, snap):
            if not revision:
                return
            # Never write user/order data or arbitrary provider extras to static storage.
            info = snap.data
            payload = info.model_dump(
                by_alias=True,
                include={"id", "slug", "game_ref", "max_rank", "subtypes", "tradable"},
            )
            payload["i18n"] = {
                lang: langrow.model_dump(include={"name", "description", "icon", "thumb"})
                for lang, langrow in info.i18n.items()
                if lang in {"en", "zh-hans"}
            }
            encoded = json.dumps(
                {"revision": revision, "item": payload, "fetched_at": snap.fetched_at.isoformat()},
                ensure_ascii=False,
            ).encode()
            if len(encoded) > 128000:
                return
            try:
                write_atomic(path, encoded)
                files = sorted(self.details_dir.glob("*.json"), key=lambda p: p.stat().st_mtime)
                for old in files[:-256]:
                    old.unlink(missing_ok=True)
            except OSError:
                pass

        async def load():
            key = hashlib.sha256(("zh-hans:" + slug).encode()).hexdigest()
            file = self.details_dir / (key + ".json")
            if hit := await asyncio.to_thread(stored, file):
                return hit
            item = Item.model_validate(await self.request("/item/" + slug))
            if item.slug != slug:
                raise ValueError("Market 返回了不匹配的商品。")
            snap = Snapshot(data=item, source=MARKET_URL + "/item/" + slug)
            await asyncio.to_thread(save, file, snap)
            return snap

        return await self.cache.get(("item", slug, "zh-hans", revision), load)

    async def orders(self, slug: str, query: MarketQuery) -> Snapshot:
        key = ("orders", slug, query.rank, query.subtype, query.platform, query.crossplay)

        async def load():
            data = await self.request(
                "/orders/item/" + slug + "/top",
                platform=query.platform,
                crossplay=query.crossplay,
                params={
                    key: value
                    for key, value in {"rank": query.rank, "subtype": query.subtype}.items()
                    if value is not None
                },
            )
            return Snapshot(
                data=TopOrders.model_validate(data),
                source=MARKET_URL + "/orders/item/" + slug + "/top",
            )

        return await self.orders_cache.get(key, load)

    async def statistics(self, slug: str) -> Snapshot:
        async def load():
            url = "https://api.warframe.market/v1/items/" + slug + "/statistics"
            data = await self.http.get_json(
                url, market=True, headers={"Platform": "pc", "Language": "en"}
            )
            closed = (
                data.get("payload", {}).get("statistics_closed") if isinstance(data, dict) else None
            )
            if not isinstance(closed, dict) or any(
                not isinstance(closed.get(key), list) for key in ("48hours", "90days")
            ):
                raise ValueError("Market 成交统计格式异常")
            return Snapshot(
                data={key: SALES.validate_python(closed[key]) for key in ("48hours", "90days")},
                source=url,
            )

        return await self.statistics_cache.get(slug, load)

    async def icon(self, item: Item) -> str:
        resource = get_grq().get("Items", item.slug, "market.slug")
        localized = item.i18n.get("zh-hans") or item.i18n.get("en")
        path = (localized.icon or localized.thumb) if localized else ""
        url = urljoin("https://warframe.market/static/assets/", path)
        parsed = urlsplit(url)
        urls = (
            [url]
            if path
            and parsed.scheme == "https"
            and parsed.netloc == "warframe.market"
            and parsed.path.startswith("/static/assets/")
            else []
        )
        return await self.images.get(resource, urls)

    async def close(self) -> None:
        if self.owns_images:
            await self.images.close()
        await self.cache.close()
        await self.orders_cache.close()
        await self.catalog_cache.close()
        await self.statistics_cache.close()
