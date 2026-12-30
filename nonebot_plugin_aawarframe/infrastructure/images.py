# Desc: 共享物品图片缓存及并发限制。
# Date: 2026-11-14
# Author: Aameow

import asyncio
import re
from time import monotonic
from urllib.parse import urlsplit

import httpx

from ..models.common import Snapshot
from .cache import AsyncTTLCache
from .static_art import PublicArtDisk, public_asset, uri


class ItemImages:
    def __init__(self, http, directory=None, *, revision="art-v1"):
        self.http = http
        self.cache = AsyncTTLCache[Snapshot](86400, 86400, max_entries=96)
        self.disk = PublicArtDisk(directory, revision)
        self.disk_lock = asyncio.Lock()
        self.limit = asyncio.Semaphore(4)
        self.failed_until = {}

    async def get(self, resource, extra_urls=()):
        name = resource.metadata.get("imageName", "") if resource else ""
        urls = []
        if isinstance(name, str) and re.fullmatch(r"[A-Za-z0-9_.-]+", name):
            # WFCD's documented image service first; both origins serve DE public item artwork.
            urls.extend(
                [
                    "https://cdn.warframestat.us/img/" + name,
                    "https://raw.githubusercontent.com/WFCD/warframe-items/master/data/img/" + name,
                ]
            )
        ident = str(getattr(resource, "id", "") or name or "")
        for url in [*urls, *extra_urls]:
            key = self.disk.key(ident, url)

            lifetime = [self.cache.ttl]

            async def load(target=url, cache_key=key, lifetime=lifetime):
                public = self.disk.path is not None and public_asset(target)
                if public and (old := await asyncio.to_thread(self.disk.read, cache_key)):
                    return Snapshot(data=old, source=target)
                async with self.limit:
                    host = urlsplit(target).netloc
                    if self.failed_until.get(host, 0) > monotonic():
                        raise ConnectionError("图片来源暂不可用")
                    try:
                        response = await asyncio.wait_for(self.http.get_response(target), 15)
                    except (httpx.TransportError, TimeoutError):
                        self.failed_until[host] = monotonic() + 60
                        raise
                    except httpx.HTTPStatusError as exc:
                        if exc.response.status_code == 404:
                            # Only this file on this origin is absent. Do not block
                            # other images or the GitHub mirror.
                            lifetime[0] = 600
                            return Snapshot(data="", source=target)
                        self.failed_until[host] = monotonic() + 60
                        raise
                mime = response.headers.get("content-type", "").split(";", 1)[0]
                if (
                    mime not in {"image/png", "image/jpeg", "image/webp"}
                    or len(response.content) > 4_000_000
                ):
                    raise ValueError("无效的物品图片")
                if public:
                    async with self.disk_lock:
                        await asyncio.to_thread(self.disk.save, cache_key, response.content, mime)
                return Snapshot(data=uri(response.content, mime), source=target)

            try:
                data = (await self.cache.get(key, load, ttl=lambda: lifetime[0])).data
                if data:
                    return data
            except Exception:
                continue
        return ""

    async def close(self):
        await self.cache.close()
