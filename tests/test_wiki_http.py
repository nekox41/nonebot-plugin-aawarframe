"""Official HTTPS authorization, session lifecycle, dispatch, and request budget."""

import asyncio
import logging
from time import monotonic
from types import SimpleNamespace
from urllib.parse import parse_qs

import httpx
import pytest

from nonebot_plugin_aawarframe.commands import router
from nonebot_plugin_aawarframe.infrastructure.wiki_http import (
    WIKI_API,
    WikiCredentials,
    WikiHttpClient,
)
from nonebot_plugin_aawarframe.models.errors import (
    WikiAccessError,
    WikiChallengeError,
    WikiUnavailableError,
)
from nonebot_plugin_aawarframe.providers.wiki import WikiProvider
from nonebot_plugin_aawarframe.services.wiki import WikiService


def http(handler, *, key="test-api-key", account="", password=None, interval=0):
    result = WikiHttpClient(
        credentials=WikiCredentials(
            aawarframe_huiji_key=key,
            aawarframe_huiji_bot_user=account,
            aawarframe_huiji_bot_password=password,
        ),
        transport=httpx.MockTransport(handler),
    )
    result.interval = interval
    return result


async def test_https_key_only_exact_origin_search_fifo_and_encoding():
    calls = []

    def handle(request):
        calls.append((request, monotonic()))
        assert str(request.url).partition("?")[0] == WIKI_API
        assert request.headers["X-Huiji-Key"] == "test-api-key"
        assert "test-api-key" not in str(request.url)
        assert "AAWarframe/" in request.headers["User-Agent"]
        assert "cookie" not in request.headers
        query = request.url.params["search"]
        assert dict(request.url.params) == {
            "action": "opensearch",
            "format": "json",
            "search": query,
            "limit": "3",
            "namespace": "0",
        }
        return httpx.Response(200, json=[query, [], [], []])

    h = http(handle, interval=0.03)
    try:
        keywords = ["伯斯顿 Prime&limit=999#test", "Frost", "Frost"]
        results = await asyncio.gather(*(WikiProvider(h).search(k) for k in keywords))
        assert [result.data.query for result in results] == keywords
        assert len(calls) == 3 and all(b[1] - a[1] >= 0.025 for a, b in zip(calls, calls[1:]))
        assert all(result.source == WIKI_API for result in results)
    finally:
        await h.close()


async def test_credentials_are_excluded_and_no_key_still_reads_local_index(tmp_path, monkeypatch):
    assert (
        WikiCredentials(
            aawarframe_huiji_key="secret", aawarframe_huiji_bot_password="pw"
        ).model_dump()
        == {}
    )

    def no_network(request):
        pytest.fail("Nothing may be sent without an authorized key")

    h = http(no_network, key=None)
    service = WikiService(WikiProvider(h), tmp_path / "wiki.sqlite3")
    monkeypatch.setattr(router, "get_runtime", lambda: SimpleNamespace(wiki=service))
    try:
        from nonebot_plugin_aawarframe.models.wiki import WikiEntry

        service.store.put(
            [
                WikiEntry(
                    title="Frost Prime",
                    description="本地",
                    url="https://warframe.huijiwiki.com/wiki/Frost",
                )
            ]
        )
        assert "本地" in (await router.dispatch("wiki", "Frost")).extract_plain_text()
        message = (await router.dispatch("wiki", "伏特")).extract_plain_text()
        assert "未配置" in message and "未找到" not in message
    finally:
        service.close()
        await h.close()


@pytest.mark.parametrize(
    "status,headers,body,exc,msg",
    [
        (403, {"cf-mitigated": "challenge"}, b"<html>private</html>", WikiChallengeError, "拦截"),
        (403, {}, b"private", WikiAccessError, "拒绝"),
        (200, {}, b'{"error":{"code":"readapidenied","info":"private"}}', WikiAccessError, "拒绝"),
        (
            200,
            {},
            b'{"error":{"code":"unexpected","info":"private"}}',
            WikiUnavailableError,
            "异常",
        ),
        (200, {}, b"<html>private</html>", WikiUnavailableError, "异常"),
        (302, {"Location": "https://other.example/api.php"}, b"", WikiAccessError, "重定向"),
        (
            307,
            {"Location": "http://warframe.huijiwiki.com/api.php"},
            b"",
            WikiAccessError,
            "重定向",
        ),
    ],
)
async def test_errors_are_distinct_sanitized_and_never_follow_redirects(
    status, headers, body, exc, msg
):
    calls = []

    def handle(request):
        calls.append(request)
        return httpx.Response(status, headers=headers, content=body)

    h = http(handle)
    try:
        with pytest.raises(exc, match=msg) as caught:
            await h.opensearch("Frost")
        assert len(calls) == 1
        assert "private" not in str(caught.value) and "test-api-key" not in str(caught.value)
    finally:
        await h.close()


async def test_retry_after_cools_down_without_hidden_retries():
    calls = []

    def handle(request):
        calls.append(monotonic())
        if len(calls) == 1:
            return httpx.Response(429, headers={"Retry-After": "0.2"})
        return httpx.Response(200, json=["Te", [], [], []])

    h = http(handle)
    try:
        result = await asyncio.gather(
            h.opensearch("Te"), h.opensearch("Te"), return_exceptions=True
        )
        assert isinstance(result[0], WikiUnavailableError) and result[1] == ["Te", [], [], []]
        assert len(calls) == 2 and calls[1] - calls[0] >= 0.19
    finally:
        await h.close()


async def test_long_retry_after_fast_fails_and_no_network():
    calls = []

    def handle(request):
        calls.append(1)
        return httpx.Response(429, headers={"Retry-After": "3600"})

    h = http(handle)
    try:
        for _ in range(2):
            with pytest.raises(WikiUnavailableError, match="限流"):
                await asyncio.wait_for(h.opensearch("x"), 1)
        assert calls == [1]
    finally:
        await h.close()


async def test_login_in_one_private_cookie_jar_expiry_and_search_from_command(
    monkeypatch, tmp_path, caplog
):
    calls = []
    logins = 0
    caplog.set_level(logging.DEBUG)
    secret = "a-local-test-password"
    session = "test-session"
    token = "secret-token"

    def handle(request):
        nonlocal logins
        # This is the DEBUG record produced by the real HTTPcore transport for login responses.
        logging.getLogger("httpcore.http11").debug(
            "receive_response_headers.complete: Set-Cookie %s", session
        )
        assert request.url.scheme == "https" and request.url.host == "warframe.huijiwiki.com"
        assert request.headers["X-Huiji-Key"] == "test-api-key"
        assert all(s not in str(request.url) for s in (secret, token, session))
        if request.method == "POST":
            body = parse_qs(request.content.decode())
            assert body == {
                "action": ["login"],
                "format": ["json"],
                "lgname": ["Owner@Test"],
                "lgpassword": [secret],
                "lgtoken": [token],
            }
            assert request.headers["cookie"] == "handshake=mock"
            calls.append("login")
            logins += 1
            return httpx.Response(
                200,
                json={"login": {"result": "Success"}},
                headers={"Set-Cookie": f"sid={session}; Secure; Path=/"},
            )
        if request.url.params["action"] == "query":
            calls.append("token")
            assert "cookie" not in request.headers
            return httpx.Response(
                200,
                json={"query": {"tokens": {"logintoken": token}}},
                headers={"Set-Cookie": "handshake=mock; Secure; Path=/"},
            )
        calls.append("search")
        assert (
            request.url.params["assert"] == "user" and f"sid={session}" in request.headers["cookie"]
        )
        q = request.url.params["search"]
        if q == "Frost" and logins == 1:
            return httpx.Response(200, json={"error": {"code": "assertuserfailed"}})
        return httpx.Response(
            200, json=[q, [q], ["条目"], ["https://warframe.huijiwiki.com/wiki/Frost"]]
        )

    h = http(handle, account="Owner@Test", password=secret)
    svc = WikiService(WikiProvider(h), tmp_path / "wiki.sqlite3")
    monkeypatch.setattr(router, "get_runtime", lambda: SimpleNamespace(wiki=svc))
    try:
        for q in ("伏特", "Frost", "Frost"):
            assert "条目" in (await router.dispatch("wiki", q)).extract_plain_text()
        assert calls == ["token", "login", "search", "search", "token", "login", "search"]
        assert all(s not in caplog.text for s in (secret, token, session, "test-api-key"))
    finally:
        svc.close()
        await h.close()
    assert not list(h.client.cookies)
    logging.getLogger("httpcore.http11").debug("unrelated-request-remains-visible")
    assert "unrelated-request-remains-visible" in caplog.text


async def test_wrong_password_is_not_repeated_or_downgraded():
    calls = []

    def handle(request):
        calls.append(request.method)
        return httpx.Response(
            200,
            json={"login": {"result": "Failed", "reason": "private"}}
            if request.method == "POST"
            else {"query": {"tokens": {"logintoken": "token"}}},
        )

    h = http(handle, account="Bot@Label", password="private")
    try:
        for _ in range(2):
            with pytest.raises(WikiAccessError, match="登录"):
                await h.opensearch("Frost")
        assert calls == ["GET", "POST"]
    finally:
        await h.close()


async def test_queued_cancel_and_shutdown():
    started = asyncio.Event()
    unblock = asyncio.Event()
    calls = []

    async def handle(request):
        calls.append(request.url.params["search"])
        started.set()
        await unblock.wait()
        return httpx.Response(200, json=["Te", [], [], []])

    h = http(handle)
    tasks = [asyncio.create_task(h.opensearch(str(i))) for i in range(3)]
    await started.wait()
    tasks[1].cancel()
    await h.close()
    results = await asyncio.gather(*tasks, return_exceptions=True)
    assert all(isinstance(r, asyncio.CancelledError) for r in results)
    assert calls == ["0"] and h.queue.empty() and h.client.is_closed
    with pytest.raises(RuntimeError, match="已关闭"):
        await h.opensearch("Te")


async def test_service_environment_configuration_is_picked_up_without_persistence(monkeypatch):
    monkeypatch.setenv("AAWARFRAME_HUIJI_KEY", "from-service-env")
    monkeypatch.delenv("AAWARFRAME_HUIJI_BOT_USER", raising=False)
    monkeypatch.delenv("AAWARFRAME_HUIJI_BOT_PASSWORD", raising=False)

    def check(request):
        assert request.headers["X-Huiji-Key"] == "from-service-env"
        return httpx.Response(200, json=["Frost", [], [], []])

    h = WikiHttpClient(transport=httpx.MockTransport(check))
    try:
        assert await h.opensearch("Frost") == ["Frost", [], [], []]
        creds = WikiCredentials.from_environment()
        assert creds.model_dump() == {} and "from-service-env" not in repr(creds)
    finally:
        await h.close()
