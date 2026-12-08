# 作用：实现 providers 层的 worldstate 功能。
# 编写日期：2026-11-07
# 作者：Aameow

from datetime import timedelta
from pathlib import Path

from pydantic import ValidationError

from ..infrastructure.cache import AsyncTTLCache
from ..infrastructure.http import HttpClient
from ..infrastructure.storage import read_json, write_json
from ..models.common import Snapshot, utcnow

WORLDSTATE_URL = "https://api.warframe.com/cdn/worldState.php"
MAX_DISK_CACHE_AGE = 300


class WorldStateProvider:
    def __init__(self, http: HttpClient, cache_dir: Path):
        self.http = http
        self.cache_dir = cache_dir
        self.cache = AsyncTTLCache[Snapshot](300, 300)

    async def fetch(self) -> Snapshot:
        async def load():
            path = self.cache_dir / "worldstate-latest.json"
            try:
                data = await self.http.get_json(WORLDSTATE_URL)
                if not isinstance(data, dict) or not data:
                    raise ValueError("官方世界状态不是有效对象")
                snapshot = Snapshot(data=data, source=WORLDSTATE_URL)
            except Exception:
                stored = await read_json(path)
                if isinstance(stored, dict):
                    try:
                        snapshot = Snapshot.model_validate(stored)
                        age = (utcnow() - snapshot.fetched_at).total_seconds()
                        if (
                            snapshot.source == WORLDSTATE_URL
                            and isinstance(snapshot.data, dict)
                            and snapshot.data
                            and 0 <= age <= MAX_DISK_CACHE_AGE
                        ):
                            return snapshot.model_copy(update={"stale": True})
                    except (ValidationError, TypeError, ValueError, OverflowError):
                        pass
                raise

            await write_json(path, snapshot.model_dump(mode="json"))
            return snapshot

        return await self.cache.get("pc", load)

    async def close(self) -> None:
        await self.cache.close()
