# 作用：通过异步 HTTP 队列查询灰机 Wiki；支持可选账号登录、指纹模拟与会话失效重登。
# 编写日期：2026-11-13
# 作者：Aameow

import asyncio
from http.cookies import SimpleCookie
from importlib.metadata import PackageNotFoundError, version
from time import monotonic
from typing import Any
from urllib.parse import urlencode, urlsplit

import httpx

from ..models.errors import WikiAuthError, WikiChallengeError, WikiGateError
from .http import retry_after
from .wiki_transport import WIKI_IMPERSONATE, WikiCurlTransport

WIKI_ORIGIN = "https://warframe.huijiwiki.com"
WIKI_API = f"{WIKI_ORIGIN}/api.php"
LOGIN_RETURN_URL = f"{WIKI_ORIGIN}/wiki/Mainpage"


def _package_version(name: str) -> str:
    """源码部署时不要求安装发行包元数据。"""
    try:
        return version(name)
    except PackageNotFoundError:
        if name == "nonebot-plugin-aawarframe":
            return "dev"
        raise


WIKI_HEADERS = {
    "User-Agent": (
        f"AAWarframe/{_package_version('nonebot-plugin-aawarframe')} "
        "(https://github.com/nekox41/nonebot-plugin-aawarframe) "
        f"curl-cffi/{version('curl-cffi')}"
    ),
    "Accept": "*/*",
    "Accept-Language": "zh-CN",
    "Accept-Encoding": "gzip, deflate, br, zstd",
}


def _validate_api_url(url: str) -> None:
    parsed = urlsplit(url)
    if (
        parsed.scheme not in {"http", "https"}
        or parsed.hostname != "warframe.huijiwiki.com"
        or parsed.path != "/api.php"
    ):
        raise ValueError("Wiki HTTP 客户端只接受本站 API 地址")


def _cookie_header_from_response(response: httpx.Response) -> str:
    cookies: dict[str, str] = {}
    for raw in response.headers.get_list("set-cookie"):
        jar = SimpleCookie()
        try:
            jar.load(raw)
        except Exception:
            continue
        for name, morsel in jar.items():
            cookies[name] = morsel.value
    return "; ".join(f"{name}={value}" for name, value in cookies.items())


def _merge_cookie_header(existing: str, response: httpx.Response) -> str:
    merged: dict[str, str] = {}
    if existing:
        for part in existing.split(";"):
            name, sep, value = part.strip().partition("=")
            if sep:
                merged[name] = value
    for raw in response.headers.get_list("set-cookie"):
        jar = SimpleCookie()
        try:
            jar.load(raw)
        except Exception:
            continue
        for name, morsel in jar.items():
            if morsel.value:
                merged[name] = morsel.value
            else:
                merged.pop(name, None)
    return "; ".join(f"{name}={value}" for name, value in merged.items())


class WikiHttpClient:
    def __init__(
        self,
        timeout: float = 30,
        *,
        username: str | None = None,
        password: str | None = None,
        client: httpx.AsyncClient | None = None,
        impersonate: str = WIKI_IMPERSONATE,
        max_cf_retries: int = 4,
        proxy: str | None = None,
    ):
        self.username = (username or "").strip()
        self.password = password or ""
        self.impersonate = impersonate
        self.proxy = proxy or None
        self.max_cf_retries = max(0, max_cf_retries)
        self.client = client or httpx.AsyncClient(
            timeout=timeout,
            transport=WikiCurlTransport(impersonate=impersonate, proxy=self.proxy),
            limits=httpx.Limits(max_connections=1, max_keepalive_connections=1),
        )
        self.queue: asyncio.Queue[tuple[str, dict, asyncio.Future]] = asyncio.Queue()
        self._worker: asyncio.Task | None = None
        self._next_request = 0.0
        self.interval = 1.0
        self._closed = False
        # 登录会话 Cookie 仅保存在内存中；匿名模式始终保持为空。
        self._session_cookie = ""

    @property
    def authenticated_enabled(self) -> bool:
        return bool(self.username and self.password)

    def is_logged_in(self) -> bool:
        return "huiji_session=" in self._session_cookie

    async def get_json(
        self,
        url: str,
        *,
        headers: dict[str, str] | None = None,
    ) -> Any:
        _validate_api_url(url)
        if self._closed:
            raise RuntimeError("Wiki 请求队列已关闭")
        safe_headers = {
            k: v
            for k, v in (headers or {}).items()
            if k.lower() in {"accept", "accept-language", "content-type"}
        }
        future = asyncio.get_running_loop().create_future()
        self.queue.put_nowait((url, safe_headers, future))
        if self._worker is None or self._worker.done():
            self._worker = asyncio.create_task(self._run(), name="aawarframe-wiki-queue")
        return await future

    async def _send_once(
        self,
        method: str,
        url: str,
        headers: dict[str, str],
        cookie_header: str,
        *,
        data: dict[str, str] | None = None,
    ) -> httpx.Response:
        current_url = url
        current_method = method
        current_data = data
        for redirect in range(4):
            while self._next_request > monotonic():
                await asyncio.sleep(self._next_request - monotonic())
            self._next_request = monotonic() + self.interval
            request_headers = {**WIKI_HEADERS, **headers}
            if cookie_header:
                request_headers["Cookie"] = cookie_header
            else:
                request_headers.pop("Cookie", None)
            if current_data is not None and current_method == "POST":
                request = httpx.Request(
                    current_method,
                    current_url,
                    headers=request_headers,
                    data=current_data,
                )
            else:
                request = httpx.Request(current_method, current_url, headers=request_headers)
            response = await self.client.send(request, follow_redirects=False)
            if response.headers.get("cf-mitigated") == "challenge" or response.status_code == 403:
                raise WikiChallengeError("Wiki API 暂时要求浏览器验证")
            if response.status_code in {429, 503}:
                self._next_request = max(
                    self._next_request,
                    monotonic() + retry_after(response.headers.get("Retry-After"), 1),
                )
            if not response.is_redirect:
                return response
            target = response.next_request
            if target is None or redirect == 3:
                raise RuntimeError("Wiki API 跳转次数过多或缺少跳转地址")
            parsed = urlsplit(str(target.url))
            if (
                parsed.scheme not in {"http", "https"}
                or parsed.hostname != "warframe.huijiwiki.com"
                or parsed.path != "/api.php"
            ):
                raise RuntimeError("Wiki API 跳转到了非本站地址")
            if current_url.startswith("https:") and parsed.scheme != "https":
                raise RuntimeError("Wiki API 请求不能从 HTTPS 降级")
            current_url = str(target.url)
            if response.status_code in {301, 302, 303}:
                current_method = "GET"
                current_data = None
        raise RuntimeError("Wiki API 跳转次数过多")

    async def _send_with_cf_retry(
        self,
        method: str,
        url: str,
        headers: dict[str, str],
        cookie_header: str,
        *,
        data: dict[str, str] | None = None,
    ) -> httpx.Response:
        last_exc: WikiChallengeError | None = None
        for attempt in range(self.max_cf_retries + 1):
            try:
                return await self._send_once(method, url, headers, cookie_header, data=data)
            except WikiChallengeError as exc:
                last_exc = exc
                if attempt >= self.max_cf_retries:
                    break
                await asyncio.sleep(min(2**attempt, 8))
        raise last_exc or WikiChallengeError("Wiki API Cloudflare 验证重试耗尽")

    async def login(self) -> None:
        if not self.authenticated_enabled:
            return
        base_headers = {"Accept": "application/json", "Accept-Language": "zh-CN"}
        # 1. 获取 logintoken 和初始匿名会话 Cookie。
        token_url = (
            WIKI_API
            + "?"
            + urlencode(
                {
                    "action": "query",
                    "meta": "tokens",
                    "type": "login",
                    "format": "json",
                }
            )
        )
        token_resp = await self._send_with_cf_retry("GET", token_url, base_headers, "")
        token_resp.raise_for_status()
        token_payload = token_resp.json()
        try:
            token = token_payload["query"]["tokens"]["logintoken"]
        except (KeyError, TypeError) as exc:
            raise WikiAuthError("灰机 Wiki 登录令牌获取失败") from exc
        cookie = _cookie_header_from_response(token_resp)

        # 2. 使用 clientlogin 提交账号密码，token 必须放在 POST body。
        login_resp = await self._send_with_cf_retry(
            "POST",
            WIKI_API,
            base_headers,
            cookie,
            data={
                "action": "clientlogin",
                "format": "json",
                "formatversion": "2",
                "logintoken": token,
                "username": self.username,
                "password": self.password,
                "loginreturnurl": LOGIN_RETURN_URL,
            },
        )
        login_resp.raise_for_status()
        merged = _merge_cookie_header(cookie, login_resp)
        try:
            payload = login_resp.json()
        except ValueError as exc:
            raise WikiAuthError("灰机 Wiki 登录响应格式异常") from exc
        status = payload.get("clientlogin", {}).get("status") if isinstance(payload, dict) else None
        if status != "PASS" or "huiji_session=" not in merged:
            raise WikiAuthError("灰机 Wiki 账号登录失败，请检查配置文件中的用户名和密码")
        self._session_cookie = merged

    @staticmethod
    def _is_gate_payload(result: Any) -> dict | None:
        if isinstance(result, dict) and isinstance(result.get("error"), dict):
            code = result["error"].get("code", "")
            if isinstance(code, str) and code.startswith("huiji-gate-"):
                return result["error"]
        return None

    @staticmethod
    def _is_permission_error(result: Any) -> bool:
        return (
            isinstance(result, dict)
            and isinstance(result.get("error"), dict)
            and result["error"].get("code") in {"readapidenied", "permissiondenied", "notloggedin"}
        )

    async def _handle_task(self, url: str, headers: dict[str, str]) -> Any:
        _validate_api_url(url)
        # 配置了完整账号密码就走登录会话；未配置时纯匿名且绝不携带会话 Cookie。
        use_login = self.authenticated_enabled
        if use_login and not self.is_logged_in():
            await self.login()

        for relogin in range(2):
            cookie = self._session_cookie if use_login else ""
            response = await self._send_with_cf_retry("GET", url, headers, cookie)
            response.raise_for_status()
            result = response.json()
            gate_error = self._is_gate_payload(result)
            if gate_error is not None:
                code = gate_error.get("code", "huiji-gate-denied")
                if code == "huiji-gate-rate":
                    # 限流错误也会被 CDN 缓存；退避一段时间，避免连续重试加重限额。
                    self._next_request = max(self._next_request, monotonic() + 60)
                # 登录会话被网关拒绝（会话失效）时清掉旧会话重新登录一次。
                if use_login and relogin == 0 and code == "huiji-gate-denied":
                    self._session_cookie = ""
                    await self.login()
                    continue
                raise WikiGateError(code, gate_error.get("info", ""))
            if use_login and relogin == 0 and self._is_permission_error(result):
                self._session_cookie = ""
                await self.login()
                continue
            return result
        return result

    async def _run(self) -> None:
        while True:
            url, headers, future = await self.queue.get()
            try:
                if future.cancelled():
                    continue
                result = await self._handle_task(url, headers)
                if not future.done():
                    future.set_result(result)
            except asyncio.CancelledError:
                future.cancel()
                raise
            except Exception as exc:
                if not future.done():
                    future.set_exception(exc)
            finally:
                self.queue.task_done()

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._worker is not None:
            self._worker.cancel()
            await asyncio.gather(self._worker, return_exceptions=True)
            self._worker = None
        while not self.queue.empty():
            _, _, future = self.queue.get_nowait()
            future.cancel()
            self.queue.task_done()
        self._session_cookie = ""
        await self.client.aclose()
