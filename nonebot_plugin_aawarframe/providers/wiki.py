"""Read at most three wiki entries via Huiji's authorized Action API."""

from ..infrastructure.wiki_http import WIKI_API, WikiHttpClient
from ..models.common import Snapshot
from ..models.errors import WikiUnavailableError
from ..models.wiki import OpenSearchResponse


class WikiProvider:
    def __init__(self, http: WikiHttpClient):
        self.http = http

    async def search(self, query: str) -> Snapshot:
        raw = await self.http.opensearch(query)
        try:
            result = OpenSearchResponse.model_validate(raw).to_result()
        except ValueError:
            # Untrusted error pages/payloads do not belong in logs, chat or SQLite.
            raise WikiUnavailableError("Wiki 搜索返回了格式异常的数据。") from None
        return Snapshot(data=result, source=WIKI_API)

    async def close(self) -> None:
        return None
