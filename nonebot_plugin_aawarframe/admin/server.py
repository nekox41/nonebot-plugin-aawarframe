import asyncio
import hashlib
import ipaddress
import json
import logging
import re
import sys
from pathlib import Path
from time import monotonic
from typing import Literal
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from ..config import PrewarmThemes, RenderTheme
from ..models.errors import UserInputError
from ..rendering.preview_data import get_preview_card
from .control import ACL

logger = logging.getLogger(__name__)
STATIC = Path(__file__).parent / "static"
OCR_MODEL_ROOT = Path(__file__).parents[1] / "assets" / "ocr"
OCR_MODEL_FILES = (
    "det.onnx",
    "rec.onnx",
    "warframe_riven_dict.txt",
    "riven_template_32.json",
)
OCR_STATUS_CACHE_SECONDS = 30
OCR_REQUIRED_DEPENDENCIES = frozenset({"PIL", "cv2", "numpy", "rapidocr", "onnxruntime"})

GROUP_AVATAR_HOSTS = frozenset({"p.qlogo.cn", "gchat.qpic.cn", "q.qlogo.cn"})


def safe_proxy_display(value) -> str:
    """Return proxy endpoint details without exposing credentials or URL paths."""
    if not value:
        return ""
    parts = urlsplit(str(value))
    host = parts.hostname or ""
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    if parts.port:
        host = f"{host}:{parts.port}"
    return f"{parts.scheme}://{host}"


def safe_group_avatar(value):
    """Only expose QQ's known HTTPS avatar hosts to the WebUI."""
    if not isinstance(value, str):
        return None
    candidate = value.strip()
    try:
        parsed = urlsplit(candidate)
        port = parsed.port
    except ValueError:
        return None
    if (
        parsed.scheme != "https"
        or parsed.hostname not in GROUP_AVATAR_HOSTS
        or parsed.username is not None
        or parsed.password is not None
        or port not in (None, 443)
    ):
        return None
    return candidate


class RuntimeConfigInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: int = Field(ge=0)
    http_timeout: float | None = Field(default=None, gt=0, le=60)
    network_proxy: str | None = Field(default=None, max_length=2048)
    render_concurrency: int | None = Field(default=None, ge=1, le=2)
    render_theme: RenderTheme | None = None
    weekly_prewarm_enabled: bool | None = None
    weekly_prewarm_themes: PrewarmThemes | None = None
    qq_native_keyboard: bool | None = None
    riven_passive: bool | None = None
    riven_passive_threshold: float | None = Field(default=None, ge=0, le=1)
    riven_passive_cooldown: float | None = Field(default=None, ge=0, le=3600)


class ConfigResetInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: int = Field(ge=0)
    group: Literal["network", "render", "riven", "qq", "all"]


class GroupInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    bot_id: str = Field(min_length=1, max_length=128)
    group_id: str = Field(min_length=1, max_length=256)
    enabled: bool


class GroupBatchItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    bot_id: str = Field(min_length=1, max_length=128)
    group_id: str = Field(min_length=1, max_length=256)
    enabled: bool


class GroupBatchInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    items: list[GroupBatchItem] = Field(min_length=1, max_length=500)


class AccessInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: int = Field(ge=0)
    acl: ACL


class SubscriptionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    bot_id: str = Field(min_length=1, max_length=128)
    group_id: str = Field(min_length=1, max_length=256)
    user_id: str = Field(min_length=1, max_length=256)
    rule: str = Field(min_length=1, max_length=500)


def mask_user_id(value: str) -> str:
    value = str(value)
    if len(value) <= 4:
        return "****"
    return value[:2] + "***" + value[-2:]


def inspect_ocr_models(model_root: Path):
    """Verify every packaged OCR model and passive-recognition template."""
    expected = {}
    model_error = None
    try:
        manifest = json.loads((model_root / "manifest.json").read_text(encoding="utf-8"))
        if not isinstance(manifest, dict) or manifest.get("version") != 1:
            raise ValueError("OCR 模型清单版本无效")
        files = manifest.get("files")
        if not isinstance(files, dict):
            raise ValueError("OCR 模型清单缺少 files 映射")
        expected = files
    except (OSError, ValueError, TypeError) as exc:
        model_error = f"OCR 模型清单不可用：{exc}"

    models = []
    for name in OCR_MODEL_FILES:
        path = model_root / name
        exists = path.is_file()
        size = 0
        digest = None
        if exists:
            try:
                size = path.stat().st_size
                digest = hashlib.sha256(path.read_bytes()).hexdigest()
            except OSError:
                exists = False
                size = 0
        models.append(
            {
                "name": name,
                "exists": exists,
                "size": size,
                "verified": bool(exists and digest and expected.get(name) == digest),
            }
        )
    ready = bool(models) and all(item["verified"] for item in models)
    if not ready and model_error is None:
        model_error = "OCR 模型文件缺失或 SHA-256 校验不匹配"
    return models, model_error, ready


def create_app(runtime):
    """Create the loopback-only WebUI application; no login or API token is required."""
    grq = runtime.grq
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    ocr_status_cache = {"interpreter": None, "expires": 0.0, "diagnostics": None}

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
            if (origin_parts.scheme, origin_parts.netloc) != (
                request_parts.scheme,
                request_parts.netloc,
            ):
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
        response.headers.update(
            {
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
                "Referrer-Policy": "no-referrer",
            }
        )
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data: https://p.qlogo.cn https://gchat.qpic.cn https://q.qlogo.cn; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
        )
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

    @app.get("/style.css")
    async def stylesheet():
        return FileResponse(STATIC / "style.css", media_type="text/css")

    @app.get("/api/session")
    async def session():
        return {"ok": True}

    @app.get("/api/config/render-preview", response_class=HTMLResponse)
    async def preview_render_template(
        feature: str = "cycles", embedded: bool = False, theme: RenderTheme | None = None
    ):
        try:
            card = get_preview_card(feature)
        except KeyError as exc:
            raise HTTPException(404, "没有该卡片预览") from exc
        selected_theme = theme or runtime.config.aawarframe_render_theme
        html = await asyncio.to_thread(runtime.renderer.html, card, theme=selected_theme)
        if embedded:
            layout = "<style>body{max-width:100%;margin-inline:auto;}</style>"
            html = html.replace("</head>", f"{layout}</head>", 1)
        return HTMLResponse(
            html,
            headers={
                "X-Frame-Options": "SAMEORIGIN",
                "Content-Security-Policy": (
                    "default-src 'none'; style-src 'unsafe-inline'; img-src data:; "
                    "frame-ancestors 'self'; base-uri 'none'; form-action 'none'; sandbox"
                ),
            },
        )

    @app.get("/api/config")
    async def get_config():
        config = runtime.config
        migration_report = None
        if hasattr(grq, "read_setting"):
            migration_report, _ = grq.read_setting("config_migration_report", None)
        return {
            "revision": runtime.config_revision,
            "migration_report": migration_report,
            "values": {
                "http_timeout": config.aawarframe_http_timeout,
                "network_proxy_configured": bool(config.aawarframe_network_proxy),
                "network_proxy_display": safe_proxy_display(config.aawarframe_network_proxy),
                "worldstate_ttl": 300,
                "market_ttl": 60,
                "render_concurrency": config.aawarframe_render_concurrency,
                "render_theme": config.aawarframe_render_theme,
                "weekly_prewarm_enabled": config.aawarframe_weekly_prewarm_enabled,
                "weekly_prewarm_themes": config.aawarframe_weekly_prewarm_themes,
                "qq_native_keyboard": config.aawarframe_qq_native_keyboard,
                "riven_passive": config.aawarframe_riven_passive,
                "riven_passive_threshold": config.aawarframe_riven_passive_threshold,
                "riven_passive_cooldown": config.aawarframe_riven_passive_cooldown,
                "ocr_python": config.aawarframe_ocr_python or sys.executable,
                "data_dir": str(config.aawarframe_cache_dir),
            },
            "metadata": {
                "http_timeout": {"default": 30, "min": 1, "max": 60, "effect": "立即生效"},
                "network_proxy": {"sensitive": True, "effect": "重启后生效"},
                "render_concurrency": {"default": 2, "min": 1, "max": 2, "effect": "重启后生效"},
                "render_theme": {
                    "default": "lacuna",
                    "options": ["relay", "lacuna", "slice"],
                    "effect": "立即生效",
                },
                "weekly_prewarm_enabled": {"default": True, "effect": "立即生效"},
                "weekly_prewarm_themes": {
                    "default": [],
                    "options": ["lacuna", "relay", "slice"],
                    "effect": "立即生效",
                },
                "qq_native_keyboard": {"default": False, "effect": "立即生效"},
                "riven_passive": {"default": False, "effect": "立即生效"},
                "riven_passive_threshold": {
                    "default": 0.72,
                    "min": 0,
                    "max": 1,
                    "effect": "立即生效",
                },
                "riven_passive_cooldown": {
                    "default": 60,
                    "min": 0,
                    "max": 3600,
                    "effect": "立即生效",
                },
            },
        }

    async def persist_runtime_config(updated, expected_revision):
        revision = await asyncio.to_thread(
            grq.write_setting, "app_config", updated.persisted(), expected_revision
        )
        runtime.config_revision = revision
        runtime.config = updated
        control = getattr(runtime, "control", None)
        if control:
            # RuntimeConfig is authoritative; Control keeps only an in-memory compatibility mirror.
            control.settings.options.http_timeout = updated.aawarframe_http_timeout
        runtime.apply_runtime_config()
        return revision

    def config_restart_requirements(previous, updated):
        changed = {
            "network_proxy": previous.aawarframe_network_proxy != updated.aawarframe_network_proxy,
            "render_concurrency": previous.aawarframe_render_concurrency
            != updated.aawarframe_render_concurrency,
        }
        return sorted(key for key, value in changed.items() if value)

    @app.put("/api/config")
    async def save_config(payload: RuntimeConfigInput):
        from ..config import RuntimeConfig

        fields = payload.model_dump(exclude_unset=True, exclude={"revision"})
        aliases = {
            "http_timeout": "aawarframe_http_timeout",
            "network_proxy": "aawarframe_network_proxy",
            "render_concurrency": "aawarframe_render_concurrency",
            "render_theme": "aawarframe_render_theme",
            "weekly_prewarm_enabled": "aawarframe_weekly_prewarm_enabled",
            "weekly_prewarm_themes": "aawarframe_weekly_prewarm_themes",
            "qq_native_keyboard": "aawarframe_qq_native_keyboard",
            "riven_passive": "aawarframe_riven_passive",
            "riven_passive_threshold": "aawarframe_riven_passive_threshold",
            "riven_passive_cooldown": "aawarframe_riven_passive_cooldown",
        }
        current = runtime.config.model_dump()
        for key, value in fields.items():
            if (
                key
                in {
                    "render_theme",
                    "qq_native_keyboard",
                    "weekly_prewarm_enabled",
                    "weekly_prewarm_themes",
                }
                and value is None
            ):
                raise HTTPException(422, "配置值不能为空")
            current[aliases[key]] = None if key == "network_proxy" and value == "" else value
        updated = RuntimeConfig.model_validate(current)
        restart_required = config_restart_requirements(runtime.config, updated)
        revision = await persist_runtime_config(updated, payload.revision)
        return {
            "ok": True,
            "revision": revision,
            "restart_required": restart_required,
        }

    @app.post("/api/config/reset")
    async def reset_config(payload: ConfigResetInput):
        from ..config import RuntimeConfig

        groups = {
            "network": ("aawarframe_http_timeout", "aawarframe_network_proxy"),
            "render": (
                "aawarframe_render_concurrency",
                "aawarframe_render_theme",
                "aawarframe_weekly_prewarm_enabled",
                "aawarframe_weekly_prewarm_themes",
            ),
            "qq": ("aawarframe_qq_native_keyboard",),
            "riven": (
                "aawarframe_riven_passive",
                "aawarframe_riven_passive_threshold",
                "aawarframe_riven_passive_cooldown",
            ),
        }
        fields = (
            tuple(field for names in groups.values() for field in names)
            if payload.group == "all"
            else groups[payload.group]
        )
        defaults = RuntimeConfig()
        current = runtime.config.model_dump()
        for field in fields:
            current[field] = getattr(defaults, field)
        updated = RuntimeConfig.model_validate(current)
        restart_required = config_restart_requirements(runtime.config, updated)
        revision = await persist_runtime_config(updated, payload.revision)
        return {
            "ok": True,
            "revision": revision,
            "restart_required": restart_required,
            "group": payload.group,
        }

    @app.get("/api/overview")
    async def overview():
        from importlib.metadata import PackageNotFoundError, version

        try:
            installed = version("nonebot-plugin-aawarframe")
        except PackageNotFoundError:
            installed = "开发版本"
        process = getattr(getattr(runtime, "ocr", None), "process", None)
        groups = getattr(getattr(runtime, "control", None), "groups", {})
        return {
            "groups": sum(
                key.split("/", 1)[-1].startswith(("qq-group:", "qq-channel:")) for key in groups
            ),
            "version": installed,
            "ocr_running": process is not None and process.returncode is None,
        }

    @app.get("/api/ocr/status")
    async def ocr_status():
        process = getattr(getattr(runtime, "ocr", None), "process", None)
        config = getattr(runtime, "config", None)
        interpreter = str(getattr(config, "aawarframe_ocr_python", None) or sys.executable)
        now = monotonic()
        diagnostics = ocr_status_cache["diagnostics"]
        if (
            diagnostics is None
            or ocr_status_cache["interpreter"] != interpreter
            or now >= ocr_status_cache["expires"]
        ):
            script = """
import importlib, importlib.metadata as md, json, sys
modules = {
    "PIL": "Pillow",
    "cv2": "opencv-python-headless",
    "numpy": "numpy",
    "rapidocr": "rapidocr",
    "onnxruntime": "onnxruntime",
}
data = {"python": sys.version.split()[0], "executable": sys.executable, "dependencies": {}}
for module, package in modules.items():
    try:
        importlib.import_module(module)
        installed, error = True, None
    except Exception as exc:
        installed, error = False, f"{type(exc).__name__}: {exc}"[:200]
    try:
        ver = md.version(package)
    except md.PackageNotFoundError:
        ver = None
    data["dependencies"][module] = {
        "package": package, "installed": installed, "version": ver, "error": error
    }
print(json.dumps(data))
"""
            python = {"path": interpreter, "available": False, "version": None}
            dependencies, check_error = {}, None
            try:
                child = await asyncio.create_subprocess_exec(
                    interpreter,
                    "-P",
                    "-c",
                    script,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                try:
                    output, errors = await asyncio.wait_for(child.communicate(), timeout=8)
                except asyncio.TimeoutError:
                    child.kill()
                    await child.wait()
                    raise TimeoutError("Python 环境检查超时")
                if child.returncode == 0:
                    checked = json.loads(output.decode("utf-8"))
                    python = {
                        "path": checked["executable"],
                        "available": True,
                        "version": checked["python"],
                    }
                    dependencies = checked.get("dependencies", {})
                    if not isinstance(dependencies, dict):
                        dependencies = {}
                else:
                    check_error = (
                        errors.decode("utf-8", errors="replace")[-500:]
                        or f"解释器退出代码：{child.returncode}"
                    )
            except Exception as exc:
                check_error = str(exc)[:500]

            models, model_error, models_ready = await asyncio.to_thread(
                inspect_ocr_models, OCR_MODEL_ROOT
            )
            diagnostics = {
                "python": python,
                "dependencies": dependencies,
                "models": models,
                "models_ready": models_ready,
                "check_error": check_error,
                "model_error": model_error,
            }
            ocr_status_cache.update(
                {
                    "interpreter": interpreter,
                    "expires": now + OCR_STATUS_CACHE_SECONDS,
                    "diagnostics": diagnostics,
                }
            )

        dependencies = diagnostics["dependencies"]
        deps_ready = OCR_REQUIRED_DEPENDENCIES.issubset(dependencies) and all(
            isinstance(item, dict) and item.get("installed", False)
            for item in dependencies.values()
        )
        running = process is not None and process.returncode is None
        crashed = process is not None and process.returncode is not None
        errors = list(getattr(getattr(runtime, "ocr", None), "errors", []))
        return {
            **diagnostics,
            "state": "running" if running else "crashed" if crashed else "stopped",
            "running": running,
            "process_returncode": process.returncode if crashed else None,
            "ready": diagnostics["python"]["available"]
            and deps_ready
            and diagnostics["models_ready"],
            "recent_errors": errors[-5:],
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
            headers = {
                "Accept": "application/vnd.github+json",
                "User-Agent": "nonebot-plugin-aawarframe",
                "X-GitHub-Api-Version": "2022-11-28",
            }
            shared = getattr(getattr(runtime, "http", None), "client", None)
            if shared is not None:
                response = await shared.get(
                    "https://api.github.com/repos/nekox41/nonebot-plugin-aawarframe/releases/latest",
                    headers=headers,
                )
            else:
                async with httpx.AsyncClient(timeout=8.0, headers=headers) as client:
                    response = await client.get(
                        "https://api.github.com/repos/nekox41/nonebot-plugin-aawarframe/releases/latest"
                    )
            if response.status_code == 404:
                value = {
                    "installed_version": installed,
                    "latest_version": None,
                    "update_available": None,
                    "release_url": None,
                    "published_at": None,
                    "release_notes": "",
                }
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
                    newer = (latest_key + (0,) * (width - len(latest_key))) > (
                        current_key + (0,) * (width - len(current_key))
                    )
                value = {
                    "installed_version": installed,
                    "latest_version": latest or None,
                    "update_available": newer,
                    "release_url": release.get("html_url"),
                    "published_at": release.get("published_at"),
                    "release_notes": str(release.get("body") or "")[:3000],
                }
            app.state.release_cache = {"checked_at": now, "value": value}
            return value
        except (httpx.HTTPError, ValueError, TypeError, AttributeError) as exc:
            logger.warning("检查 GitHub Release 失败：%s", exc)
            raise HTTPException(502, "暂时无法获取 GitHub Release 信息，请稍后重试。") from exc

    @app.get("/api/groups")
    async def groups():
        from nonebot import get_bots

        now = monotonic()
        cache = getattr(app.state, "group_info_cache", {})
        subscription_store = getattr(getattr(runtime, "subscriptions", None), "store", None)
        subscription_counts = subscription_store.group_counts() if subscription_store else {}
        bots = get_bots()
        items = []
        for key, enabled in sorted(runtime.control.groups.items()):
            bot_id, group_id = key.split("/", 1)
            if not group_id.startswith(("qq-group:", "qq-channel:")):
                continue
            cached = cache.get(key)
            if not cached or now - cached["checked_at"] >= 900:
                info, bot = {}, bots.get(bot_id)
                if (
                    bot is not None
                    and getattr(bot, "type", None) == "QQ"
                    and group_id.startswith("qq-group:")
                ):
                    try:
                        getter = getattr(bot, "get_group_info", None)
                        if callable(getter):
                            value = await getter(
                                group_id=group_id.removeprefix("qq-group:")
                                if group_id.startswith("qq-group:")
                                else group_id
                            )
                            info = (
                                value.model_dump()
                                if hasattr(value, "model_dump")
                                else value
                                if isinstance(value, dict)
                                else {}
                            )
                    except Exception as exc:
                        logger.debug("获取群资料失败（%s）：%s", group_id, exc)
                name = str(info.get("group_name") or info.get("groupName") or "").strip()
                number = None
                avatar = info.get("group_avatar") or info.get("avatar_url") or info.get("avatar")
                avatar = safe_group_avatar(avatar)
                cached = {
                    "name": name or (f"QQ群 {number}" if number else ""),
                    "number": number,
                    "avatar": avatar,
                    "checked_at": now,
                }
                cache[key] = cached
            items.append(
                {
                    "bot_id": bot_id,
                    "group_id": group_id,
                    "name": cached["name"],
                    "number": cached["number"],
                    "avatar": cached["avatar"],
                    "enabled": enabled,
                    "subscription_count": subscription_counts.get(key, 0),
                }
            )
        app.state.group_info_cache = cache
        return {"items": items}

    @app.put("/api/groups/batch")
    async def update_groups(payload: GroupBatchInput):
        updates = {}
        for item in payload.items:
            key = f"{item.bot_id}/{item.group_id}"
            if key in updates:
                raise HTTPException(422, "批量操作中包含重复群组")
            if (
                not item.group_id.startswith(("qq-group:", "qq-channel:"))
                or key not in runtime.control.groups
            ):
                raise HTTPException(404, "批量操作包含未知群组")
            updates[(item.bot_id, item.group_id)] = item.enabled
        runtime.control.set_groups(updates)
        return {"ok": True, "updated": len(updates)}

    @app.put("/api/groups")
    async def update_group(payload: GroupInput):
        if (
            not payload.group_id.startswith(("qq-group:", "qq-channel:"))
            or f"{payload.bot_id}/{payload.group_id}" not in runtime.control.groups
        ):
            raise HTTPException(404, "未知群组")
        runtime.control.set_group(payload.bot_id, payload.group_id, payload.enabled)
        return {"ok": True}

    @app.get("/api/access")
    async def get_access():
        control = runtime.control
        return {"revision": control.revision, "acl": control.settings.acl.model_dump()}

    @app.put("/api/access")
    async def update_access(payload: AccessInput):
        control = runtime.control
        settings = control.settings.model_copy(update={"acl": payload.acl})
        revision = await control.update_async(settings.model_dump(), payload.revision)
        return {"ok": True, "revision": revision}

    @app.get("/api/subscriptions")
    async def list_subscriptions():
        service = getattr(runtime, "subscriptions", None)
        store = getattr(service, "store", None)
        if store is None:
            return {"items": [], "total": 0}
        group_cache = getattr(app.state, "group_info_cache", {})
        rows = store.all_active_with_status()
        items = []
        for subscription, status in rows:
            key = f"{subscription.bot_id}/{subscription.group_id}"
            group = group_cache.get(key, {})
            fallback_name = (
                f"QQ群 {subscription.group_id}" if subscription.group_id.isdigit() else "QQ群"
            )
            items.append(
                {
                    "id": subscription.id,
                    "number": subscription.number,
                    "bot_id": subscription.bot_id,
                    "group_id": subscription.group_id,
                    "group_name": group.get("name") or fallback_name,
                    "user_hint": mask_user_id(subscription.user_id),
                    "kind": subscription.kind,
                    "label": subscription.label,
                    "status": status,
                    "read_only": not subscription.group_id.startswith(("qq-group:", "qq-channel:")),
                    "created_at": subscription.created_at.isoformat(timespec="seconds"),
                }
            )
        return {"items": items, "total": sum(not item["read_only"] for item in items)}

    @app.post("/api/subscriptions")
    async def create_subscription(payload: SubscriptionInput):
        service = getattr(runtime, "subscriptions", None)
        if service is None:
            raise HTTPException(503, "订阅服务暂不可用")
        if (
            not payload.group_id.startswith(("qq-group:", "qq-channel:"))
            or f"{payload.bot_id}/{payload.group_id}" not in runtime.control.groups
        ):
            raise HTTPException(404, "未知群组")
        if any(char.isspace() or ord(char) < 32 for char in payload.user_id):
            raise HTTPException(400, "用户 ID 不能包含空白或控制字符")
        try:
            message = await service.handle(
                "subscribe",
                payload.rule.strip(),
                (payload.bot_id, payload.group_id, payload.user_id),
            )
        except UserInputError as exc:
            raise HTTPException(400, str(exc)) from exc
        return {"ok": True, "message": message}

    @app.delete("/api/subscriptions/{subscription_id}")
    async def delete_subscription(subscription_id: int):
        service = getattr(runtime, "subscriptions", None)
        store = getattr(service, "store", None)
        if store is None:
            raise HTTPException(503, "订阅服务暂不可用")
        if not store.remove_admin(subscription_id):
            raise HTTPException(404, "未找到该订阅")
        return {"ok": True}

    @app.get("/api/status")
    async def status():
        domains, total = [], 0
        for name, domain in getattr(grq, "domains", {}).items():
            resources = getattr(domain, "resources", {})
            count = len(resources)
            enabled = sum(1 for item in resources.values() if getattr(item, "enabled", True))
            total += count
            domains.append(
                {
                    "name": name,
                    "title": getattr(domain, "title", name),
                    "count": count,
                    "enabled": enabled,
                }
            )
        market = getattr(grq, "market_index", None)
        if market is not None:
            resources = getattr(market, "resources", {})
            count = len(resources)
            enabled = sum(1 for item in resources.values() if getattr(item, "enabled", True))
            total += count
            domains.append(
                {"name": "Market", "title": "可交易物品", "count": count, "enabled": enabled}
            )
        protocols, bot_count = {}, 0
        try:
            from nonebot import get_bots, get_driver

            driver = get_driver()
            adapters = getattr(driver, "_adapters", {})
            for adapter in adapters.values() if isinstance(adapters, dict) else adapters:
                getter = getattr(adapter, "get_name", None)
                label = getter() if callable(getter) else type(adapter).__name__
                protocols[str(label)] = {"name": str(label), "enabled": True, "bots": 0}
            bots = get_bots()
            bot_count = len(bots)
            for bot in bots.values():
                adapter = getattr(bot, "adapter", None)
                getter = getattr(adapter, "get_name", None)
                label = getter() if callable(getter) else str(getattr(bot, "type", "未知协议"))
                protocols.setdefault(label, {"name": label, "enabled": True, "bots": 0})
                protocols[label]["bots"] += 1
        except Exception:
            logger.debug("读取 NoneBot 协议信息失败", exc_info=True)
        renderer = getattr(runtime, "renderer", None)
        return {
            "ok": True,
            "protocols": list(protocols.values()),
            "bot_count": bot_count,
            "resources": domains,
            "resource_count": total,
            "renderer": dict(getattr(renderer, "metrics", {})) if renderer else {},
        }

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
        raise RuntimeError(
            "当前 FastAPI Driver 未提供可用的 server_app，无法注册 AaWarframe WebUI。"
        )
    if any(getattr(route, "name", None) == "aawarframe-webui" for route in server_app.routes):
        return
    server_app.mount(WEBUI_MOUNT_PATH, create_app(runtime), name="aawarframe-webui")
    config = getattr(driver, "config", None)
    host, port = getattr(config, "host", "127.0.0.1"), getattr(config, "port", 8080)
    logger.info(
        "WebUI 已注册到 NoneBot FastAPI Driver：http://%s:%s%s/", host, port, WEBUI_MOUNT_PATH
    )
