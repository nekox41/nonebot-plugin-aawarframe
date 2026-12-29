# 作用：验证 Wiki libcurl 传输的指纹配置、Cookie 隔离、解压处理和资源释放。
# 编写日期：2026-11-13
# 作者：Aameow

from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from nonebot_plugin_aawarframe.infrastructure.wiki_http import WIKI_HEADERS
from nonebot_plugin_aawarframe.infrastructure.wiki_transport import (
    WIKI_IMPERSONATE,
    WikiCurlTransport,
)


class _FakeJar:
    def __init__(self):
        self.cleared = 0

    def clear(self):
        self.cleared += 1


def _mock_session(payload):
    return SimpleNamespace(
        request=AsyncMock(return_value=payload),
        cookies=_FakeJar(),
        close=AsyncMock(),
    )


async def test_decompressed_body_is_not_decoded_twice_and_public_headers_forwarded(monkeypatch):
    payload = SimpleNamespace(
        status_code=200,
        headers=httpx.Headers(
            [
                ("content-type", "application/json"),
                ("content-encoding", "gzip"),
                ("content-length", "999"),
                ("cf-cache-status", "HIT"),
                ("set-cookie", "huiji_session=secret; Path=/"),
                ("set-cookie", "__cf_bm=abc; Path=/"),
            ]
        ),
        content=b'["Te",[],[],[]]',
    )
    session = _mock_session(payload)
    monkeypatch.setattr(
        "nonebot_plugin_aawarframe.infrastructure.wiki_transport.AsyncSession",
        lambda **kwargs: session,
    )
    async with httpx.AsyncClient(transport=WikiCurlTransport()) as client:
        response = await client.get(
            "https://warframe.huijiwiki.com/api.php",
            headers={
                **WIKI_HEADERS,
                "Cookie": "huiji_session=explicit",
                "Authorization": "private",
            },
        )
        assert response.json() == ["Te", [], [], []]
        assert response.headers["cf-cache-status"] == "HIT"
        assert response.headers.get_list("set-cookie") == [
            "huiji_session=secret; Path=/",
            "__cf_bm=abc; Path=/",
        ]
        kwargs = session.request.await_args.kwargs
        assert kwargs["impersonate"] == WIKI_IMPERSONATE
        assert kwargs["discard_cookies"] is True
        assert kwargs["headers"]["cookie"] == "huiji_session=explicit"
        assert "authorization" not in {k.lower() for k in kwargs["headers"]}
    assert session.cookies.cleared >= 2
    session.close.assert_awaited_once()


async def test_transport_impersonate_is_not_chrome(monkeypatch):
    session = _mock_session(
        SimpleNamespace(
            status_code=200,
            headers={"content-type": "application/json"},
            content=b'["Te",[],[],[]]',
        )
    )
    monkeypatch.setattr(
        "nonebot_plugin_aawarframe.infrastructure.wiki_transport.AsyncSession",
        lambda **kwargs: session,
    )
    transport = WikiCurlTransport()
    assert transport.impersonate == "safari18_0"
    assert WIKI_IMPERSONATE == "safari18_0"


async def test_anonymous_request_never_leaks_session_cookie(monkeypatch):
    payload = SimpleNamespace(
        status_code=200,
        headers={"content-type": "application/json"},
        content=b'["Te",[],[],[]]',
    )
    session = _mock_session(payload)
    monkeypatch.setattr(
        "nonebot_plugin_aawarframe.infrastructure.wiki_transport.AsyncSession",
        lambda **kwargs: session,
    )
    async with httpx.AsyncClient(transport=WikiCurlTransport()) as client:
        await client.get("https://warframe.huijiwiki.com/api.php")
        headers = {k.lower(): v for k, v in session.request.await_args.kwargs["headers"].items()}
        assert "cookie" not in headers
        assert "huiji_session" not in str(headers)


@pytest.mark.parametrize("proxy", [None, "socks5h://127.0.0.1:40000"])
async def test_transport_passes_proxy_to_session_request(monkeypatch, proxy):
    payload = SimpleNamespace(
        status_code=200,
        headers={"content-type": "application/json"},
        content=b'["Te",[],[],[]]',
    )
    session = _mock_session(payload)
    monkeypatch.setattr(
        "nonebot_plugin_aawarframe.infrastructure.wiki_transport.AsyncSession",
        lambda **kwargs: session,
    )
    async with httpx.AsyncClient(transport=WikiCurlTransport(proxy=proxy)) as client:
        await client.get("https://warframe.huijiwiki.com/api.php")
        assert session.request.await_args.kwargs["proxy"] == proxy
