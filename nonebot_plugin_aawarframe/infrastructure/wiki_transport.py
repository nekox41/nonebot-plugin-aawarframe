# 作用：以异步 libcurl 传输维基请求，使用非 Chrome 浏览器指纹并隔离会话 Cookie。
# 编写日期：2026-11-13
# 作者：Aameow

import httpx
from curl_cffi.requests import AsyncSession

# Cloudflare 当前对 chrome 指纹返回挑战页；safari17_0 / firefox133 / edge101 实测可通过。
WIKI_IMPERSONATE = "safari17_0"
# 仅保留调用方明确传入的 Cookie；未传时绝不携带会话 Cookie，避免 CDN 回源触发 huiji-gate。
_ANONYMOUS_MARKER = "__cf_bm="
FORWARDED_HEADERS = ("accept", "accept-encoding", "accept-language", "user-agent", "content-type")


class WikiCurlTransport(httpx.AsyncBaseTransport):
    def __init__(self, *, impersonate: str = WIKI_IMPERSONATE, proxy: str | None = None):
        self.impersonate = impersonate
        self.proxy = proxy
        self.session = AsyncSession(
            max_clients=1,
            impersonate=impersonate,
            trust_env=False,
            discard_cookies=True,
        )

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        headers = {
            name: request.headers[name]
            for name in FORWARDED_HEADERS
            if name in request.headers
        }
        cookie_header = request.headers.get("cookie")
        cookies_jar = getattr(self.session, "cookies", None)
        if cookies_jar is not None:
            # curl_cffi 会把 session cookie jar 合并进请求；每次清空 jar 并只透传
            # 调用方显式给出的 Cookie 头，保证匿名请求完全不带 huiji_session。
            cookies_jar.clear()
        if cookie_header is None:
            headers["cookie"] = _ANONYMOUS_MARKER
        else:
            headers["cookie"] = cookie_header

        response = await self.session.request(
            request.method,
            str(request.url),
            headers=headers,
            content=await request.aread() if request.method != "GET" else None,
            impersonate=self.impersonate,
            proxy=self.proxy,
            default_headers=True,
            allow_redirects=False,
            discard_cookies=True,
            accept_encoding="gzip, deflate, br, zstd",
            timeout=request.extensions.get("timeout", {}).get("read") or 30,
        )
        # 清空传输过程中可能写入的 cookie，凭据只由上层显式管理。
        if cookies_jar is not None:
            cookies_jar.clear()
        # libcurl 已解压响应，移除传输编码信息，防止 HTTPX 再次解压。
        multi_items = getattr(response.headers, "multi_items", None)
        raw_items = multi_items() if multi_items is not None else response.headers.items()
        items = list(raw_items)
        response_headers = [
            (key, value)
            for key, value in items
            if key.lower()
            not in {"content-encoding", "content-length", "transfer-encoding", "set-cookie"}
        ]
        response_headers.extend(
            (key, value) for key, value in items if key.lower() == "set-cookie"
        )
        return httpx.Response(
            response.status_code,
            headers=response_headers,
            content=response.content,
            request=request,
            extensions={"http_version": b"HTTP/1.1"},
        )

    async def aclose(self) -> None:
        await self.session.close()
