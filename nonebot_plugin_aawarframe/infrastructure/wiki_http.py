"""Single-origin, queued Huiji Action API client. No browser impersonation or cookie import."""

import asyncio
import logging
import os
from contextvars import ContextVar
from importlib.metadata import PackageNotFoundError, version
from time import monotonic
from typing import Any

import httpx
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from ..models.errors import WikiAccessError, WikiChallengeError, WikiUnavailableError
from ..models.wiki import WIKI_RESULT_LIMIT
from .http import retry_after

WIKI_API = "https://warframe.huijiwiki.com/api.php"
try:
    _version = version("nonebot-plugin-aawarframe")
except PackageNotFoundError:
    _version = "dev"


class WikiCredentials(BaseModel):
    """Host-injected secrets, independent of the public WebUI/SQLite configuration."""

    model_config = ConfigDict(hide_input_in_errors=True)
    aawarframe_huiji_key: SecretStr | None = Field(default=None, repr=False, exclude=True)
    aawarframe_huiji_bot_user: str = Field(default="", repr=False, exclude=True)
    aawarframe_huiji_bot_password: SecretStr | None = Field(default=None, repr=False, exclude=True)

    @classmethod
    def from_environment(cls) -> "WikiCredentials":
        # NoneBot can dump the full contents of its own .env at debug level.
        # Use only named process-level secrets; do not add them to its config registry.
        return cls.model_validate(
            {
                name: os.environ[name.upper()]
                for name in cls.model_fields
                if name.upper() in os.environ
            }
        )


# HTTPcore's DEBUG trace includes full response headers (including Set-Cookie).
# Silence only wire traces emitted in this request's task, not other plugin traffic.
_in_wiki_request = ContextVar("aawarframe_wiki_request", default=False)


class _WikiWireFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        return not _in_wiki_request.get() or record.levelno > logging.DEBUG


_wire_filter = _WikiWireFilter()


class _SessionExpired(Exception):
    pass


class WikiHttpClient:
    def __init__(
        self,
        timeout: float = 20,
        *,
        credentials: WikiCredentials | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        self._auth = credentials or WikiCredentials.from_environment()
        for name in ("httpcore.connection", "httpcore.http11", "http.cookiejar"):
            logging.getLogger(name).addFilter(_wire_filter)
        self.client = httpx.AsyncClient(
            timeout=timeout,
            transport=transport,
            trust_env=False,
            follow_redirects=False,
            limits=httpx.Limits(max_connections=1, max_keepalive_connections=1),
            headers={
                "User-Agent": f"AAWarframe/{_version} (https://github.com/nekox41/nonebot-plugin-aawarframe)",
                "Accept": "application/json",
                "Accept-Language": "zh-CN",
            },
        )
        self.queue: asyncio.Queue[tuple[str, asyncio.Future]] = asyncio.Queue(maxsize=32)
        self._worker: asyncio.Task | None = None
        self._next_request = 0.0
        self._login_rejected = False
        self._logged_in = False
        self.interval = 1.0
        self._closed = False

    async def opensearch(self, keyword: str) -> Any:
        if self._closed:
            raise RuntimeError("Wiki 请求队列已关闭")
        if not self._auth.aawarframe_huiji_key:
            raise WikiAccessError("Wiki 在线查询未配置灰机 API 授权。")
        if self.queue.full():
            raise WikiUnavailableError("Wiki 查询队列已满，请稍后重试。")
        future = asyncio.get_running_loop().create_future()
        self.queue.put_nowait((keyword, future))
        if self._worker is None or self._worker.done():
            self._worker = asyncio.create_task(self._run(), name="aawarframe-wiki-queue")
        return await future

    async def _wire(self, *, params=None, data=None, future) -> Any:
        delay = self._next_request - monotonic()
        if delay > 15:
            raise WikiUnavailableError("Wiki 正在限流，请稍后重试。")
        if delay > 0:
            await asyncio.sleep(delay)
        if future.cancelled():
            return None
        self._next_request = monotonic() + self.interval
        key = self._auth.aawarframe_huiji_key.get_secret_value()
        if not key.isascii() or not key.isprintable() or key != key.strip():
            raise WikiAccessError("Wiki API 密钥格式无效。")
        scope = _in_wiki_request.set(True)
        try:
            response = await self.client.request(
                "GET" if data is None else "POST",
                WIKI_API,
                params=params,
                data=data,
                headers={"X-Huiji-Key": key},
            )
        except httpx.RequestError:
            raise WikiUnavailableError("Wiki 网络连接失败，请稍后重试。") from None
        finally:
            _in_wiki_request.reset(scope)
        if response.headers.get("cf-mitigated", "").lower() == "challenge":
            raise WikiChallengeError("Wiki 站点拦截了此次 API 请求。")
        if response.status_code in {429, 503}:
            self._next_request = max(
                self._next_request,
                monotonic() + retry_after(response.headers.get("Retry-After"), self.interval),
            )
            if response.status_code == 429:
                raise WikiUnavailableError("Wiki 正在限流，请稍后重试。")
        if response.is_redirect:
            raise WikiAccessError("Wiki API 返回重定向，未转发凭据。")
        try:
            doc = response.json()
        except ValueError:
            doc = None
        error = doc.get("error") if isinstance(doc, dict) else None
        code = error.get("code") if isinstance(error, dict) else None
        if not isinstance(code, str):
            code = ""
        if code == "assertuserfailed":
            raise _SessionExpired()
        if response.status_code in {401, 403} or code in {
            "readapidenied",
            "permissiondenied",
            "badaccess-groups",
            "badaccess",
        }:
            raise WikiAccessError("Wiki API 拒绝访问，请检查站点授权或密钥有效期。")
        if code in {"maxlag", "ratelimited"}:
            self._next_request = max(
                self._next_request,
                monotonic() + retry_after(response.headers.get("Retry-After"), 5),
            )
            raise WikiUnavailableError("Wiki 暂时繁忙，请稍后重试。")
        if not response.is_success or doc is None or error is not None:
            raise WikiUnavailableError("Wiki API 暂时不可用或返回了异常数据。")
        return doc

    async def _login(self, user: str, password: SecretStr, future: asyncio.Future) -> None:
        # BotPasswords, if enabled on this wiki: no main account password, SSO or MFA fallback.
        if self._login_rejected:
            raise WikiAccessError("Wiki 机器人登录已被拒绝，请检查配置并重启。")
        self.client.cookies.clear()
        reply = await self._wire(
            params={"action": "query", "meta": "tokens", "type": "login", "format": "json"},
            future=future,
        )
        if future.cancelled():
            return
        try:
            token = reply["query"]["tokens"]["logintoken"]
        except (KeyError, TypeError):
            token = None
        if not isinstance(token, str) or not token:
            raise WikiUnavailableError("Wiki 未返回机器人登录所需的令牌。")
        result = await self._wire(
            data={
                "action": "login",
                "format": "json",
                "lgname": user,
                "lgpassword": password.get_secret_value(),
                "lgtoken": token,
            },
            future=future,
        )
        if future.cancelled():
            return
        login = result.get("login") if isinstance(result, dict) else None
        if not isinstance(login, dict) or login.get("result") != "Success":
            self.client.cookies.clear()
            self._login_rejected = True
            raise WikiAccessError("Wiki 机器人登录失败，请检查机器人密码和站点权限。")
        self._logged_in = True

    async def _search(self, keyword: str, future: asyncio.Future) -> Any:
        user = self._auth.aawarframe_huiji_bot_user.strip()
        password = self._auth.aawarframe_huiji_bot_password
        account, _, label = user.rpartition("@")
        if bool(user) != bool(password) or (user and not (account and label)):
            raise WikiAccessError("Wiki 机器人登录配置不完整，请使用站点签发的机器人账号和密码。")
        params = {
            "action": "opensearch",
            "format": "json",
            "search": keyword,
            "limit": WIKI_RESULT_LIMIT,
            "namespace": 0,
        }
        if user:
            params["assert"] = "user"
        for attempt in range(2):
            if user and password and not self._logged_in:
                await self._login(user, password, future)
            if future.cancelled():
                return None
            try:
                return await self._wire(params=params, future=future)
            except _SessionExpired:
                self.client.cookies.clear()
                self._logged_in = False
                if not user or attempt:
                    self._login_rejected = bool(user)
                    raise WikiAccessError("Wiki 登录身份未通过验证。") from None
        raise AssertionError("unreachable")

    async def _run(self) -> None:
        while True:
            keyword, future = await self.queue.get()
            try:
                if not future.cancelled():
                    result = await self._search(keyword, future)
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
        while not self.queue.empty():
            _, future = self.queue.get_nowait()
            future.cancel()
            self.queue.task_done()
        self.client.cookies.clear()
        await self.client.aclose()
