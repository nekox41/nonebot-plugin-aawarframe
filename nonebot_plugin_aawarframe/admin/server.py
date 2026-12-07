import asyncio
import ipaddress
import json
import logging
import re
import sys
from pathlib import Path
from time import monotonic
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field

logger = logging.getLogger(__name__)
STATIC = Path(__file__).parent / "static"


class RuntimeConfigInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    http_timeout: float | None = Field(default=None, gt=0, le=60)
    network_proxy: str | None = Field(default=None, max_length=2048)
    render_concurrency: int | None = Field(default=None, ge=1, le=2)
    riven_passive: bool | None = None
    riven_passive_threshold: float | None = Field(default=None, ge=0, le=1)
    riven_passive_cooldown: float | None = Field(default=None, ge=0, le=3600)


class GroupInput(BaseModel):
    bot_id: str
    group_id: str
    enabled: bool


def create_app(runtime):
    """Create the loopback-only WebUI application; no login or API token is required."""
    grq = runtime.grq
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def protect(request, call_next):
        client_host = request.client.host if request.client else ""
        try:
            client_is_loopback = ipaddress.ip_address(client_host).is_loopback
        except ValueError:
            client_is_loopback = client_host == "localhost"
        if not client_is_loopback:
            return JSONResponse({"detail": "仅允许本机访问 WebUI"}, 403)
        try:
            request_host = urlsplit(f"//{request.headers.get('host', '')}").hostname
        except ValueError:
            request_host = None
        if request_host not in {"127.0.0.1", "localhost", "::1"}:
            return JSONResponse({"detail": "仅允许通过本机地址访问 WebUI"}, 400)
        origin = request.headers.get("origin")
        if origin:
            origin_parts = urlsplit(origin)
            request_parts = urlsplit(str(request.url))
            if (origin_parts.scheme, origin_parts.netloc) != (request_parts.scheme, request_parts.netloc):
                return JSONResponse({"detail": "不允许跨站请求"}, 403)
        limit = 2_000_000
        length = request.headers.get("content-length")
        if length and (not length.isdigit() or int(length) > limit):
            return JSONResponse({"detail": "请求内容过大"}, 413)
        if request.method in {"POST", "PUT", "PATCH"}:
            chunks, size = [], 0
            async for chunk in request.stream():
                size += len(chunk)
                if size > limit:
                    return JSONResponse({"detail": "请求内容过大"}, 413)
                chunks.append(chunk)
            request._body = b"".join(chunks)
        response = await call_next(request)
        response.headers.update({
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
            "X-Frame-Options": "DENY",
            "Content-Security-Policy": "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
        })
        return response

    @app.exception_handler(ValueError)
    async def invalid(request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=409)

    @app.get("/")
    async def home():
        return FileResponse(STATIC / "index.html")

    @app.get("/app.js")
    async def javascript():
        return FileResponse(STATIC / "app.js", media_type="text/javascript")

    @app.get("/favicon.svg")
    async def favicon():
        return FileResponse(STATIC / "favicon.svg", media_type="image/svg+xml")

    @app.get("/style.css")
    async def stylesheet():
        return FileResponse(STATIC / "style.css", media_type="text/css")

    @app.get("/api/session")
    async def session():
        return {"ok": True}

    @app.get("/api/config")
    async def get_config():
        config = runtime.config
        return {"revision": runtime.config_revision, "values": {
            "http_timeout": config.aawarframe_http_timeout,
            "network_proxy": str(config.aawarframe_network_proxy) if config.aawarframe_network_proxy else "",
            "worldstate_ttl": 300, "market_ttl": 60,
            "render_concurrency": config.aawarframe_render_concurrency,
            "riven_passive": config.aawarframe_riven_passive,
            "riven_passive_threshold": config.aawarframe_riven_passive_threshold,
            "riven_passive_cooldown": config.aawarframe_riven_passive_cooldown,
            "data_dir": str(config.aawarframe_cache_dir),
        }}

    @app.put("/api/config")
    async def save_config(payload: RuntimeConfigInput):
        from ..config import RuntimeConfig
        fields = payload.model_dump(exclude_unset=True)
        aliases = {
            "http_timeout": "aawarframe_http_timeout",
            "network_proxy": "aawarframe_network_proxy",
            "render_concurrency": "aawarframe_render_concurrency",
            "riven_passive": "aawarframe_riven_passive",
            "riven_passive_threshold": "aawarframe_riven_passive_threshold",
            "riven_passive_cooldown": "aawarframe_riven_passive_cooldown",
        }
        current = runtime.config.model_dump()
        for key, value in fields.items():
            current[aliases[key]] = None if key == "network_proxy" and value == "" else value
        updated = RuntimeConfig.model_validate(current)
        changed = {
            key for key, field in aliases.items()
            if getattr(runtime.config, field) != getattr(updated, field)
        }
        runtime.config_revision = await asyncio.to_thread(
            grq.write_setting, "app_config", updated.persisted(), runtime.config_revision
        )
        runtime.config = updated
        control = getattr(runtime, "control", None)
        if control and "http_timeout" in fields:
            options = control.settings.options.model_copy(update={"http_timeout": fields["http_timeout"]})
            settings = control.settings.model_copy(update={"options": options})
            await control.update_async(settings.model_dump(), control.revision)
        runtime.apply_runtime_config()
        return {"ok": True, "restart_required": sorted({"network_proxy", "render_concurrency"} & changed)}

    @app.get("/api/overview")
    async def overview():
        from importlib.metadata import PackageNotFoundError, version
        try:
            installed = version("nonebot-plugin-aawarframe")
        except PackageNotFoundError:
            installed = "开发版本"
        process = getattr(getattr(runtime, "ocr", None), "process", None)
        groups = getattr(getattr(runtime, "control", None), "groups", {})
        return {"groups": len(groups), "version": installed,
                "ocr_running": process is not None and process.returncode is None}

    @app.get("/api/ocr/status")
    async def ocr_status():
        process = getattr(getattr(runtime, "ocr", None), "process", None)
        config = getattr(runtime, "config", None)
        interpreter = str(getattr(config, "aawarframe_ocr_python", None) or sys.executable)
        script = """
import importlib.metadata as md, importlib.util, json, sys
modules = {"PIL":"Pillow","cv2":"opencv-python-headless","numpy":"numpy","rapidocr":"rapidocr","onnxruntime":"onnxruntime"}
data = {"python":sys.version.split()[0],"executable":sys.executable,"dependencies":{}}
for module, package in modules.items():
    try: installed = importlib.util.find_spec(module) is not None
    except (ImportError, ValueError): installed = False
    try: ver = md.version(package)
    except md.PackageNotFoundError: ver = None
    data["dependencies"][module] = {"package":package,"installed":installed,"version":ver}
print(json.dumps(data))
"""
        python = {"path": interpreter, "available": False, "version": None}
        dependencies, check_error = {}, None
        try:
            child = await asyncio.create_subprocess_exec(
                interpreter, "-P", "-c", script,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            )
            try:
                output, errors = await asyncio.wait_for(child.communicate(), timeout=8)
            except asyncio.TimeoutError:
                child.kill()
                await child.wait()
                raise TimeoutError("Python 环境检查超时")
            if child.returncode == 0:
                checked = json.loads(output.decode("utf-8"))
                python = {"path": checked["executable"], "available": True, "version": checked["python"]}
                dependencies = checked["dependencies"]
            else:
                check_error = errors.decode("utf-8", errors="replace")[-500:] or f"解释器退出代码：{child.returncode}"
        except (OSError, ValueError, TypeError, TimeoutError) as exc:
            check_error = str(exc)
        model_root = Path(__file__).parents[1] / "assets" / "ocr"
        models = []
        for name in ("det.onnx", "rec.onnx", "warframe_riven_dict.txt"):
            path = model_root / name
            exists = path.is_file()
            models.append({"name": name, "exists": exists, "size": path.stat().st_size if exists else 0})
        running = process is not None and process.returncode is None
        crashed = process is not None and process.returncode is not None
        deps_ready = bool(dependencies) and all(item["installed"] for item in dependencies.values())
        models_ready = all(item["exists"] for item in models)
        errors = list(getattr(getattr(runtime, "ocr", None), "errors", []))
        return {
            "state": "running" if running else "crashed" if crashed else "stopped",
            "running": running, "process_returncode": process.returncode if crashed else None,
            "python": python, "dependencies": dependencies, "models": models,
            "ready": python["available"] and deps_ready and models_ready,
            "check_error": check_error, "recent_errors": errors[-5:],
        }

    @app.get("/api/updates")
    async def check_updates():
        from importlib.metadata import PackageNotFoundError, version
        try:
            installed = version("nonebot-plugin-aawarframe")
        except PackageNotFoundError:
            installed = "开发版本"
        cache = getattr(app.state, "release_cache", None)
        now = monotonic()
        if cache and now - cache["checked_at"] < 900:
            return {**cache["value"], "installed_version": installed}
        import httpx
        try:
            headers = {"Accept":"application/vnd.github+json","User-Agent":"nonebot-plugin-aawarframe","X-GitHub-Api-Version":"2022-11-28"}
            shared = getattr(getattr(runtime, "http", None), "client", None)
            if shared is not None:
                response = await shared.get("https://api.github.com/repos/nekox41/nonebot-plugin-aawarframe/releases/latest", headers=headers)
            else:
                async with httpx.AsyncClient(timeout=8.0, headers=headers) as client:
                    response = await client.get("https://api.github.com/repos/nekox41/nonebot-plugin-aawarframe/releases/latest")
            if response.status_code == 404:
                value = {"installed_version":installed,"latest_version":None,"update_available":None,"release_url":None,"published_at":None,"release_notes":""}
            else:
                response.raise_for_status()
                release = response.json()
                if not isinstance(release, dict):
                    raise ValueError("GitHub Release 响应格式无效")
                latest = str(release.get("tag_name") or "").strip()
                def version_key(value):
                    match = re.match(r"^v?(\d+(?:\.\d+)*)", value)
                    return tuple(int(part) for part in match.group(1).split(".")) if match else None
                current_key, latest_key = version_key(installed), version_key(latest)
                newer = None
                if current_key is not None and latest_key is not None:
                    width = max(len(current_key), len(latest_key))
                    newer = (latest_key + (0,) * (width-len(latest_key))) > (current_key + (0,) * (width-len(current_key)))
                value = {"installed_version":installed,"latest_version":latest or None,"update_available":newer,
                         "release_url":release.get("html_url"),"published_at":release.get("published_at"),
                         "release_notes":str(release.get("body") or "")[:3000]}
            app.state.release_cache = {"checked_at":now,"value":value}
            return value
        except (httpx.HTTPError, ValueError, TypeError, AttributeError) as exc:
            logger.warning("检查 GitHub Release 失败：%s", exc)
            raise HTTPException(502, "暂时无法获取 GitHub Release 信息，请稍后重试。") from exc

    @app.get("/api/groups")
    async def groups():
        from nonebot import get_bots
        now = monotonic()
        cache = getattr(app.state, "group_info_cache", {})
        bots = get_bots()
        items = []
        for key, enabled in sorted(runtime.control.groups.items()):
            bot_id, group_id = key.split("/", 1)
            cached = cache.get(key)
            if not cached or now - cached["checked_at"] >= 900:
                info, bot = {}, bots.get(bot_id)
                if bot is not None:
                    try:
                        getter = getattr(bot, "get_group_info", None)
                        if callable(getter):
                            value = await getter(group_id=group_id.removeprefix("qq-group:") if group_id.startswith("qq-group:") else group_id)
                            info = value.model_dump() if hasattr(value, "model_dump") else value if isinstance(value, dict) else {}
                    except Exception as exc:
                        logger.debug("获取群资料失败（%s）：%s", group_id, exc)
                name = str(info.get("group_name") or info.get("groupName") or "").strip()
                number = group_id if group_id.isdigit() else None
                avatar = info.get("group_avatar") or info.get("avatar_url") or info.get("avatar")
                if not avatar and number:
                    avatar = f"https://p.qlogo.cn/gh/{number}/{number}/100/"
                cached = {"name":name or (f"QQ群 {number}" if number else ""),"number":number,
                          "avatar":str(avatar) if avatar else None,"checked_at":now}
                cache[key] = cached
            items.append({"bot_id":bot_id,"group_id":group_id,"name":cached["name"],
                          "number":cached["number"],"avatar":cached["avatar"],"enabled":enabled})
        app.state.group_info_cache = cache
        return {"items":items}

    @app.put("/api/groups")
    async def update_group(payload: GroupInput):
        if f"{payload.bot_id}/{payload.group_id}" not in runtime.control.groups:
            raise HTTPException(404, "未知群组")
        runtime.control.set_group(payload.bot_id, payload.group_id, payload.enabled)
        return {"ok": True}

    @app.get("/api/status")
    async def status():
        domains, total = [], 0
        for name, domain in getattr(grq, "domains", {}).items():
            resources = getattr(domain, "resources", {})
            count = len(resources)
            enabled = sum(1 for item in resources.values() if getattr(item, "enabled", True))
            total += count
            domains.append({"name":name,"title":getattr(domain,"title",name),"count":count,"enabled":enabled})
        market = getattr(grq, "market_index", None)
        if market is not None:
            resources = getattr(market, "resources", {})
            count = len(resources)
            enabled = sum(1 for item in resources.values() if getattr(item, "enabled", True))
            total += count
            domains.append({"name":"Market","title":"可交易物品","count":count,"enabled":enabled})
        protocols, bot_count = {}, 0
        try:
            from nonebot import get_bots, get_driver
            driver = get_driver()
            adapters = getattr(driver, "_adapters", {})
            for adapter in (adapters.values() if isinstance(adapters, dict) else adapters):
                getter = getattr(adapter, "get_name", None)
                label = getter() if callable(getter) else type(adapter).__name__
                protocols[str(label)] = {"name":str(label),"enabled":True,"bots":0}
            bots = get_bots()
            bot_count = len(bots)
            for bot in bots.values():
                adapter = getattr(bot, "adapter", None)
                getter = getattr(adapter, "get_name", None)
                label = getter() if callable(getter) else str(getattr(bot, "type", "未知协议"))
                protocols.setdefault(label, {"name":label,"enabled":True,"bots":0})
                protocols[label]["bots"] += 1
        except Exception:
            logger.debug("读取 NoneBot 协议信息失败", exc_info=True)
        renderer = getattr(runtime, "renderer", None)
        return {"ok":True,"protocols":list(protocols.values()),"bot_count":bot_count,
                "resources":domains,"resource_count":total,
                "renderer":dict(getattr(renderer,"metrics",{})) if renderer else {}}

    return app


WEBUI_MOUNT_PATH = "/aawarframe"


def register_webui(driver, runtime) -> None:
    driver_type = getattr(driver, "type", None)
    if not isinstance(driver_type, str) or driver_type.split("+", 1)[0] != "fastapi":
        raise RuntimeError(
            "AaWarframe WebUI 需要 NoneBot FastAPI Driver。"
            "请安装：nb driver install fastapi；并将 DRIVER 设置为 "
            "~fastapi+~httpx+~websockets（保留你现有的客户端驱动）。"
        )
    server_app = getattr(driver, "server_app", None)
    if not isinstance(server_app, FastAPI):
        raise RuntimeError("当前 FastAPI Driver 未提供可用的 server_app，无法注册 AaWarframe WebUI。")
    if any(getattr(route, "name", None) == "aawarframe-webui" for route in server_app.routes):
        return
    server_app.mount(WEBUI_MOUNT_PATH, create_app(runtime), name="aawarframe-webui")
    config = getattr(driver, "config", None)
    host, port = getattr(config, "host", "127.0.0.1"), getattr(config, "port", 8080)
    logger.info("WebUI 已注册到 NoneBot FastAPI Driver：http://%s:%s%s/", host, port, WEBUI_MOUNT_PATH)
