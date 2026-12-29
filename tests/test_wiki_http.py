# 作用：验证 Wiki 队列限速、跳转、登录会话、匿名无 Cookie 与错误处理。
# 编写日期：2026-11-13
# 作者：Aameow

import asyncio
from time import monotonic

import httpx
import pytest

from nonebot_plugin_aawarframe.infrastructure.wiki_http import WikiHttpClient
from nonebot_plugin_aawarframe.models.errors import WikiAuthError, WikiChallengeError, WikiGateError
from nonebot_plugin_aawarframe.providers.wiki import WikiProvider

API = "https://warframe.huijiwiki.com/api.php?action=opensearch&search=Te"


async def test_fifo_rate_limit_without_search_cache():
    calls = []

    async def handle(request):
        calls.append((request.url.path, request.url.params["search"], monotonic()))
        assert "AAWarframe/" in request.headers["User-Agent"]
        assert (
            "https://github.com/nekox41/nonebot-plugin-aawarframe" in request.headers["User-Agent"]
        )
        assert request.headers["Accept-Encoding"] == "gzip, deflate, br, zstd"
        return httpx.Response(200, json=[request.url.params["search"], [], [], []])

    http = WikiHttpClient(client=httpx.AsyncClient(transport=httpx.MockTransport(handle)))
    provider = WikiProvider(http)
    try:
        results = await asyncio.gather(*(provider.search(key) for key in ["A", "A", "B"]))
        assert [r.data.query for r in results] == ["A", "A", "B"]
        assert [key for _, key, _ in calls] == ["A", "A", "B"]
        assert all(b[2] - a[2] >= 0.99 for a, b in zip(calls, calls[1:]))
    finally:
        await provider.close()
        await http.close()


async def test_redirects_only_to_same_host():
    calls = []

    async def handle(request):
        calls.append(str(request.url))
        if request.url.scheme == "http":
            return httpx.Response(
                301, headers={"Location": str(request.url.copy_with(scheme="https"))}
            )
        return httpx.Response(200, json=["A", [], [], []])

    http = WikiHttpClient(client=httpx.AsyncClient(transport=httpx.MockTransport(handle)))
    try:
        http.interval = 0.01
        result = await http.get_json(API.replace("https://", "http://"))
        assert result == ["A", [], [], []]
        assert len(calls) == 2
    finally:
        await http.close()


async def test_retry_after_cools_down_following_requests_without_hidden_retries():
    calls = []

    def handle(request):
        calls.append(monotonic())
        if len(calls) == 1:
            return httpx.Response(429, headers={"Retry-After": "1.2"})
        return httpx.Response(200, json=["Te", [], [], []])

    http = WikiHttpClient(client=httpx.AsyncClient(transport=httpx.MockTransport(handle)))
    try:
        results = await asyncio.gather(
            http.get_json(API), http.get_json(API), return_exceptions=True
        )
        assert isinstance(results[0], httpx.HTTPStatusError)
        assert results[1] == ["Te", [], [], []]
        assert len(calls) == 2 and calls[1] - calls[0] >= 1.19
    finally:
        await http.close()


async def test_independent_same_keyword_queries_are_not_coalesced():
    started, release = asyncio.Event(), asyncio.Event()
    calls = []

    async def handle(request):
        calls.append(request)
        started.set()
        await release.wait()
        return httpx.Response(200, json=["Te", [], [], []])

    http = WikiHttpClient(client=httpx.AsyncClient(transport=httpx.MockTransport(handle)))
    provider = WikiProvider(http)
    first = asyncio.create_task(provider.search("Te"))
    second = asyncio.create_task(provider.search("Te"))
    try:
        await started.wait()
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
        release.set()
        assert (await second).data.query == "Te"
        await provider.search("Te")
        assert len(calls) == 3
    finally:
        release.set()
        await provider.close()
        await http.close()


async def test_shutdown_cancels_active_and_queued_requests():
    started = asyncio.Event()

    async def handle(request):
        started.set()
        await asyncio.Event().wait()

    http = WikiHttpClient(client=httpx.AsyncClient(transport=httpx.MockTransport(handle)))
    tasks = [asyncio.create_task(http.get_json(API)) for _ in range(3)]
    await started.wait()
    await http.close()
    results = await asyncio.gather(*tasks, return_exceptions=True)
    assert all(isinstance(result, asyncio.CancelledError) for result in results)
    assert http.queue.empty() and http.client.is_closed
    with pytest.raises(RuntimeError):
        await http.get_json(API)


async def test_foreign_redirect_is_rejected_without_following_it():
    calls = []

    def handle(request):
        calls.append(request)
        return httpx.Response(302, headers={"Location": "https://other.example/api.php"})

    http = WikiHttpClient(client=httpx.AsyncClient(transport=httpx.MockTransport(handle)))
    try:
        with pytest.raises(RuntimeError, match="非本站"):
            await http.get_json(API)
        assert len(calls) == 1
    finally:
        await http.close()


async def test_api_challenge_retries_then_raises_when_persistent():
    calls = []

    def handle(request):
        calls.append(request)
        return httpx.Response(403, headers={"Cf-Mitigated": "challenge"})

    http = WikiHttpClient(
        max_cf_retries=2,
        client=httpx.AsyncClient(transport=httpx.MockTransport(handle)),
    )
    http.interval = 0.01
    provider = WikiProvider(http)
    try:
        with pytest.raises(WikiChallengeError):
            await provider.search("Te")
        assert len(calls) == 3
    finally:
        await provider.close()
        await http.close()


async def test_cf_challenge_recovers_on_retry():
    calls = []

    def handle(request):
        calls.append(request)
        if len(calls) == 1:
            return httpx.Response(403, headers={"Cf-Mitigated": "challenge"})
        return httpx.Response(
            200, json=["Te", ["Te"], ["d"], ["https://warframe.huijiwiki.com/wiki/Te"]]
        )

    http = WikiHttpClient(
        max_cf_retries=2,
        client=httpx.AsyncClient(transport=httpx.MockTransport(handle)),
    )
    http.interval = 0.01
    try:
        result = await http.get_json(API)
        assert result[0] == "Te"
        assert len(calls) == 2
    finally:
        await http.close()


async def test_anonymous_mode_sends_no_session_cookie():
    cookies = []

    def handle(request):
        cookies.append(request.headers.get("Cookie", ""))
        return httpx.Response(
            200,
            headers={"Set-Cookie": "huiji_session=anon_cookie; Path=/"},
            json=["Te", [], [], []],
        )

    http = WikiHttpClient(client=httpx.AsyncClient(transport=httpx.MockTransport(handle)))
    http.interval = 0.01
    try:
        await http.get_json(API)
        await http.get_json(API)
        assert all("huiji_session=" not in c for c in cookies)
        assert not http.is_logged_in()
    finally:
        await http.close()


async def test_login_flow_posts_token_and_uses_session_cookie():
    seen = []

    def handle(request):
        seen.append((request.method, request.headers.get("Cookie", ""), request))
        if request.method == "GET" and request.url.params.get("meta") == "tokens":
            return httpx.Response(
                200,
                headers={"Set-Cookie": "huiji_session=anon_sess; Path=/"},
                json={"query": {"tokens": {"logintoken": "tok123"}}},
            )
        if request.method == "POST":
            body = request.content.decode()
            assert "action=clientlogin" in body
            assert "logintoken=tok123" in body
            assert "username=user1" in body
            assert "password=p%40ss" in body
            return httpx.Response(
                200,
                headers={"Set-Cookie": "huiji_session=auth_sess; Path=/"},
                json={"clientlogin": {"status": "PASS", "username": "user1"}},
            )
        assert request.headers.get("Cookie", "").find("huiji_session=auth_sess") >= 0
        return httpx.Response(
            200, json=["Valkyr", ["Valkyr"], ["d"], ["https://warframe.huijiwiki.com/wiki/Valkyr"]]
        )

    http = WikiHttpClient(
        username="user1",
        password="p@ss",
        client=httpx.AsyncClient(transport=httpx.MockTransport(handle)),
    )
    http.interval = 0.01
    try:
        result = await http.get_json(API)
        assert result[0] == "Valkyr"
        assert http.is_logged_in()
        # token GET + login POST + search GET
        assert len(seen) == 3
    finally:
        await http.close()


async def test_login_failure_raises_wiki_auth_error():
    def handle(request):
        if request.url.params.get("meta") == "tokens":
            return httpx.Response(200, json={"query": {"tokens": {"logintoken": "tok"}}})
        return httpx.Response(200, json={"clientlogin": {"status": "FAIL", "message": "wrong"}})

    http = WikiHttpClient(
        username="user1",
        password="bad",
        client=httpx.AsyncClient(transport=httpx.MockTransport(handle)),
    )
    http.interval = 0.01
    try:
        with pytest.raises(WikiAuthError):
            await http.get_json(API)
    finally:
        await http.close()


async def test_gate_denied_relogs_in_once_with_credentials():
    state = {"login": 0, "search": 0}

    def handle(request):
        if request.url.params.get("meta") == "tokens":
            return httpx.Response(200, json={"query": {"tokens": {"logintoken": "tok"}}})
        if request.method == "POST":
            state["login"] += 1
            return httpx.Response(
                200,
                headers={"Set-Cookie": f"huiji_session=sess{state['login']}; Path=/"},
                json={"clientlogin": {"status": "PASS"}},
            )
        state["search"] += 1
        if "huiji_session=sess2" in request.headers.get("Cookie", ""):
            return httpx.Response(200, json=["Te", [], [], []])
        return httpx.Response(200, json={"error": {"code": "huiji-gate-denied", "info": "denied"}})

    http = WikiHttpClient(
        username="u",
        password="p",
        client=httpx.AsyncClient(transport=httpx.MockTransport(handle)),
    )
    http.interval = 0.01
    try:
        assert (await http.get_json(API)) == ["Te", [], [], []]
        assert state["login"] == 2 and state["search"] == 2
    finally:
        await http.close()


async def test_anonymous_gate_denied_raises_wiki_gate_error_without_relogin():
    calls = []

    def handle(request):
        calls.append(request)
        return httpx.Response(200, json={"error": {"code": "huiji-gate-denied", "info": "denied"}})

    http = WikiHttpClient(client=httpx.AsyncClient(transport=httpx.MockTransport(handle)))
    http.interval = 0.01
    try:
        with pytest.raises(WikiGateError) as exc_info:
            await http.get_json(API)
        assert exc_info.value.code == "huiji-gate-denied"
        assert len(calls) == 1
    finally:
        await http.close()


async def test_partial_credentials_fall_back_to_anonymous():
    seen = []

    def handle(request):
        seen.append(request)
        return httpx.Response(200, json=["Te", [], [], []])

    http = WikiHttpClient(
        username="only-user",
        password=None,
        client=httpx.AsyncClient(transport=httpx.MockTransport(handle)),
    )
    http.interval = 0.01
    try:
        assert not http.authenticated_enabled
        await http.get_json(API)
        assert len(seen) == 1
        assert "huiji_session" not in seen[0].headers.get("Cookie", "")
    finally:
        await http.close()


async def test_partial_password_only_falls_back_to_anonymous():
    http = WikiHttpClient(
        username=None,
        password="only-pass",
        client=httpx.AsyncClient(
            transport=httpx.MockTransport(lambda r: httpx.Response(200, json=[]))
        ),
    )
    try:
        assert not http.authenticated_enabled
    finally:
        await http.close()


async def test_default_client_passes_proxy_to_wiki_transport(monkeypatch):
    from nonebot_plugin_aawarframe.infrastructure import wiki_http

    seen = {}
    fake_transport = httpx.MockTransport(
        lambda request: httpx.Response(200, json=["Te", [], [], []])
    )

    def build_transport(*, impersonate, proxy):
        seen["impersonate"] = impersonate
        seen["proxy"] = proxy
        return fake_transport

    monkeypatch.setattr(wiki_http, "WikiCurlTransport", build_transport)
    http = WikiHttpClient(proxy="socks5h://127.0.0.1:40000")
    try:
        assert http.proxy == "socks5h://127.0.0.1:40000"
        assert seen == {
            "impersonate": "safari18_0",
            "proxy": "socks5h://127.0.0.1:40000",
        }
    finally:
        await http.close()
