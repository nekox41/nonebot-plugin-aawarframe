# 作用：提供挂载在 NoneBot FastAPI Driver 上的本机管理 API 和网页管理台。
# 编写日期：2026-11-13
# 作者：Aameow

import asyncio
import base64
import hashlib
import hmac
import ipaddress
import json
import logging
import re
import sys
from io import BytesIO
from datetime import datetime, timezone
from zipfile import ZIP_DEFLATED, ZipFile
from pathlib import Path
from time import monotonic
from typing import Literal
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from jinja2 import TemplateSyntaxError
from pydantic import BaseModel, ConfigDict, Field

from ..models.common import Card
from ..rendering.preview_data import get_preview_card
from ..rendering.live_preview import capture_live_previews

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


class ControlUpdateInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: int = Field(ge=0)
    settings: dict


class SubscriptionDeleteInput(BaseModel):
    subscription_id: int = Field(gt=0)


class GroupInput(BaseModel):
    bot_id: str
    group_id: str
    enabled: bool


class AliasInput(BaseModel):
    item_id: str
    alias: str = Field(min_length=1, max_length=120)


class ArbitrationInput(BaseModel):
    node_id: str
    grade: Literal["S", "A", "B", "C", "D", "F"]
    vitus_per_minute: float = Field(ge=0, allow_inf_nan=False)


class EditorInput(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    content: str = Field(max_length=1_000_000)
    revision: str = Field(min_length=64, max_length=64)


class EditorCreateInput(BaseModel):
    kind: Literal["html"]
    name: str = Field(min_length=1, max_length=80)
    content: str = Field(max_length=1_000_000)


class PreviewInput(BaseModel):
    template: str = Field(min_length=1, max_length=80)


class PreviewSelectionInput(BaseModel):
    feature: str = Field(min_length=1, max_length=80)
    html_template: str = Field(min_length=1, max_length=240)


class FeatureTemplateInput(BaseModel):
    feature: str = Field(min_length=1, max_length=80)
    template: str = Field(min_length=1, max_length=240)
    content: str = Field(max_length=1_000_000)
    revision: str | None = Field(default=None, min_length=64, max_length=64)


class EditorVersionInput(BaseModel):
    kind: Literal["html"]
    feature: str = Field(default="global", min_length=1, max_length=80)
    name: str = Field(min_length=1, max_length=80)
    content: str = Field(max_length=1_000_000)


 作用：提供挂载在 NoneBot FastAPI Driver 上的本机管理 API 和网页管理台。
# 编写日期：2026-11-13
# 作者：Aameow

import asyncio
import base64
import hashlib
import hmac
import ipaddress
import json
import logging
import re
import sys
from io import BytesIO
from datetime import datetime, timezone
from zipfile import ZIP_DEFLATED, ZipFile
from pathlib import Path
from time import monotonic
from typing import Literal
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from jinja2 import TemplateSyntaxError
from pydantic import BaseModel, ConfigDict, Field

from ..models.common import Card
from ..rendering.preview_data import get_preview_card
from ..rendering.live_preview import capture_live_previews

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


class ControlUpdateInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: int = Field(ge=0)
    settings: dict


class SubscriptionDeleteInput(BaseModel):
    subscription_id: int = Field(gt=0)


class GroupInput(BaseModel):
    bot_id: str
    group_id: str
    enabled: bool


class AliasInput(BaseModel):
    item_id: str
    alias: str = Field(min_length=1, max_length=120)


class ArbitrationInput(BaseModel):
    node_id: str
    grade: Literal["S", "A", "B", "C", "D", "F"]
    vitus_per_minute: float = Field(ge=0, allow_inf_nan=False)


class EditorInput(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    content: str = Field(max_length=1_000_000)
    revision: str = Field(min_length=64, max_length=64)


class EditorCreateInput(BaseModel):
    kind: Literal["html"]
    name: str = Field(min_length=1, max_length=80)
    content: str = Field(max_length=1_000_000)


class PreviewInput(BaseModel):
    template: str = Field(min_length=1, max_length=80)


class PreviewSelectionInput(BaseModel):
    feature: str = Field(min_length=1, max_length=80)
    html_template: str = Field(min_length=1, max_length=240)


class EditorVersionInput(BaseModel):
    kind: Literal["html"]
    feature: str = Field(default="global", min_length=1, max_length=80)
    name: str = Field(min_length=1, max_length=80)
    content: str = Field(max_length=1_000_000)


EDITOR_TEMPLATES = {
    "arbitration.html", "archimedea.html", "attributes.html", "bounties.html",
    "card.html", "challenge_bounties.html", "commands.html", "fissures.html",
    "market.html", "nightwave.html", "operations.html", "relics.html",
    "riven_analysis.html", "riven_market.html", "riven_values.html", "trend.html",
    "void_trader.html", "weekly.html",
}
PREVIEW_CATALOG = [
    ("cycles", "环境周期", "cycles/default.html", "地球、夜灵平原等周期状态"),
    ("fissures", "虚空裂缝", "fissures/default.html", "裂缝等级、任务与剩余时间"),
    ("steel_fissures", "钢铁裂缝", "steel_fissures/default.html", "钢铁之路裂缝任务"),
    ("railjack_fissures", "九重天裂缝", "railjack_fissures/default.html", "九重天虚空风暴任务"),
    ("arbitration", "仲裁排期", "arbitration/default.html", "当前仲裁和后续轮换"),
    ("market", "Market 挂单", "market/default.html", "在线卖家与买家列表"),
    ("sortie", "突击任务", "sortie/default.html", "阶段任务与特殊条件"),
    ("archon", "执刑官猎杀", "archon/default.html", "执刑官弱点与阶段任务"),
    ("invasions", "入侵任务", "invasions/default.html", "阵营进度与任务奖励"),
    ("parts", "Prime 部件来源", "parts/default.html", "部件对应的遗物来源"),
    ("relics", "遗物奖励", "relics/default.html", "遗物奖励概率和白金价格"),
    ("trend", "成交趋势", "trend/default.html", "成交量与价格变化"),
    ("riven_analysis", "紫卡分析", "riven_analysis/default.html", "词条评估与分析结果"),
    ("attributes", "紫卡词条表", "attributes/default.html", "词条缩写和名称"),
    ("commands", "命令列表", "commands/default.html", "可用命令速查"),
    ("riven_market", "紫卡市场", "riven_market/default.html", "紫卡挂单和筛选条件"),
    ("riven_values", "紫卡数值", "riven_values/default.html", "武器家族词条数值"),
    ("void_trader", "虚空商人", "void_trader/default.html", "货单和杜卡德价格"),
    ("weekly", "每周轮换", "weekly/default.html", "每周奖励与轮换表"),
    ("nightwave", "午夜电波", "nightwave/default.html", "挑战任务与声望"),
    ("archimedea", "深层科研", "archimedea/default.html", "偏差与精英风险"),
    ("bounties", "普通赏金", "bounties/default.html", "赏金等级与声望"),
    ("challenge_bounties", "挑战赏金", "challenge_bounties/default.html", "任务目标与奖励"),
]


def _feature_ids() -> set[str]:
    return {item[0] for item in PREVIEW_CATALOG}


def _rendering_root() -> Path:
    return Path(__file__).parents[1] / "rendering" / "html"


def _editor_paths(name: str, override_dir: Path):
    match = re.fullmatch(r"html/([a-z0-9_-]+)/([\w-]+)\.html", name)
    if not match or match.group(1) not in _feature_ids():
        raise HTTPException(404, "模板必须位于对应功能的模板目录中")
    relative = Path(match.group(1)) / (match.group(2) + ".html")
    return _rendering_root() / relative, override_dir / "html" / relative


def _html_options(override_dir: Path, feature: str) -> list[dict[str, str]]:
    if feature not in _feature_ids():
        raise HTTPException(404, "找不到此功能")
    roots = [_rendering_root() / feature, override_dir / "html" / feature]
    names = set()
    for root in roots:
        if root.is_dir():
            names.update(path.relative_to(root.parent).as_posix() for path in root.glob("*.html") if path.is_file())
    return [{"id": name, "title": Path(name).name} for name in sorted(names)]


def _file_revision(content: str) -> str:
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def _sample_fields(card: Card, renderer) -> list[dict[str, str]]:
    context = renderer.template_context(card)
    sample = {
        "card": card.model_dump(mode="json"),
        "page": context["page"],
        "total": context["total"],
        "trend_charts": [
            [period.model_dump(mode="json"), chart]
            for period, chart in context["trend_charts"]
        ],
    }
    fields: list[dict[str, str]] = []

    def visit(path: str, value, depth: int = 0):
        example = json.dumps(value, ensure_ascii=False, default=str)
        if len(example) > 100:
            example = example[:97] + "..."
        fields.append({
            "path": path,
            "placeholder": "{{ " + path + " }}",
            "example": example,
        })
        if depth >= 6:
            return
        if isinstance(value, dict):
            for key, child in value.items():
                visit(f"{path}.{key}", child, depth + 1)
        elif isinstance(value, list) and value:
            visit(f"{path}[0]", value[0], depth + 1)

    for key, value in sample.items():
        visit(key if key != "card" else "card", value)
    return fields

def create_app(runtime, override_dir: Path | None = None):
    """Create the loopback-only WebUI application; no login or API token is required."""
    grq = runtime.grq
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def protect(request, call_next):
        # Loopback binding alone is not enough: reject DNS-rebinding Host headers
        # and cross-origin browser writes now that the UI has no login token.
        # Validate the HTTP authority supplied by the client, not a reconstructed
        # URL whose host may be affected by ASGI server/proxy metadata.
        client_host = request.client.host if request.client else ""
        try:
            client_is_loopback = ipaddress.ip_address(client_host).is_loopback
        except ValueError:
            client_is_loopback = client_host == "localhost"
        if not client_is_loopback:
            return JSONResponse({"detail": "仅允许本机访问 WebUI"}, 403)

        host_header = request.headers.get("host", "")
        try:
            request_host = urlsplit(f"//{host_header}").hostname
        except ValueError:
            request_host = None
        if request_host not in {"127.0.0.1", "localhost", "::1"}:
            return JSONResponse({"detail": "仅允许通过本机地址访问 WebUI"}, 400)

        origin = request.headers.get("origin")
        if origin:
            origin_parts = urlsplit(origin)
            request_parts = urlsplit(str(request.url))
            if (origin_parts.scheme, origin_parts.netloc) != (
                request_parts.scheme, request_parts.netloc
            ):
                return JSONResponse({"detail": "不允许跨站请求"}, 403)

        limit = 2_000_000
        length = request.headers.get("content-length")
        if length and (not length.isdigit() or int(length) > limit):
            return JSONResponse({"detail": "请求内容过大"}, 413)
        # 同时限制没有 Content-Length 的分块上传。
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
                "X-Frame-Options": "DENY",
                "Content-Security-Policy": "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
            }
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

    @app.get("/favicon.svg")
    async def favicon():
        return FileResponse(STATIC / "favicon.svg", media_type="image/svg+xml")

    @app.get("/style.css")
    async def stylesheet():
        return FileResponse(STATIC / "style.css", media_type="text/css")

    # The middleware enforces loopback-only access, so no login gate is required.
    auth = []
    selections = {"templates": {}}

    @app.get("/api/session", dependencies=auth)
    async def session():
        return {"ok": True}

    @app.get("/api/items", dependencies=auth)
    async def items(q: str = ""):
        if len(q) > 200:
            raise HTTPException(400, "查询内容过长")
        if not q.strip():
            return {"items": []}
        index = grq.domains["Items"]
        result = grq.search("Items", q)
        selected = {r.id: r for r in result.candidates}
        key = q.casefold()
        for resource in index.resources.values():
            if len(selected) >= 30:
                break
            if (
                resource.enabled
                and key
                in " ".join([resource.id, *resource.names.values(), *resource.aliases]).casefold()
            ):
                selected.setdefault(resource.id, resource)
        return {
            "items": [
                {
                    "id": r.id,
                    "name": r.name(),
                    "name_en": r.names.get("en", ""),
                    "tradable": r.metadata.get("market_tradable", False),
                    "market_slug": r.identifiers.get("market.slug"),
                }
                for r in selected.values()
                if r.enabled
            ]
        }

    @app.get("/api/aliases", dependencies=auth)
    async def aliases():
        return {"items": await asyncio.to_thread(grq.list_aliases)}

    @app.post("/api/aliases", dependencies=auth)
    async def add_alias(payload: AliasInput):
        await asyncio.to_thread(grq.add_alias, payload.item_id, payload.alias)
        return {"ok": True}

    @app.delete("/api/aliases", dependencies=auth)
    async def delete_alias(payload: AliasInput):
        await asyncio.to_thread(grq.delete_alias, payload.item_id, payload.alias)
        return {"ok": True}

    @app.get("/api/arbitration/nodes", dependencies=auth)
    async def arbitration_nodes():
        return {"items": runtime.arbitration.list_nodes()}

    @app.put("/api/arbitration/nodes", dependencies=auth)
    async def save_arbitration(payload: ArbitrationInput):
        await asyncio.to_thread(runtime.arbitration.save_node, **payload.model_dump())
        runtime.renderer.cache.entries.clear()
        return {"ok": True}

    @app.get("/api/control", dependencies=auth)
    async def get_control():
        control = runtime.control
        return {"revision": control.revision, "settings": control.settings.model_dump()}

    @app.put("/api/control", dependencies=auth)
    async def save_control(payload: ControlUpdateInput):
        revision = await runtime.control.update_async(payload.settings, payload.revision)
        return {"ok": True, "revision": revision}

    @app.get("/api/config", dependencies=auth)
    async def get_config():
        config = runtime.config
        control = getattr(runtime, "control", None)
        return {
            "revision": runtime.config_revision,
            "values": {
                "http_timeout": config.aawarframe_http_timeout,
                "network_proxy": str(config.aawarframe_network_proxy) if config.aawarframe_network_proxy else "",
                "worldstate_ttl": 300,
                "market_ttl": 60,
                "render_concurrency": config.aawarframe_render_concurrency,
                "riven_passive": config.aawarframe_riven_passive,
                "riven_passive_threshold": config.aawarframe_riven_passive_threshold,
                "riven_passive_cooldown": config.aawarframe_riven_passive_cooldown,
                "data_dir": str(config.aawarframe_cache_dir),
            },
        }

    @app.put("/api/config", dependencies=auth)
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
        control_option_fields = {"http_timeout"}
        control_updates = {key: value for key, value in fields.items() if key in control_option_fields}
        current = runtime.config.model_dump()
        changed_fields = set()
        for key, value in fields.items():
            if key == "network_proxy" and value == "":
                value = None
            field_name = aliases[key]
            if current[field_name] != value:
                changed_fields.add(key)
            current[field_name] = value
        updated = RuntimeConfig.model_validate(current)
        changed_fields = {
            key for key, field_name in aliases.items()
            if getattr(runtime.config, field_name) != getattr(updated, field_name)
        }
        runtime.config_revision = await asyncio.to_thread(
            grq.write_setting, "app_config", updated.persisted(), runtime.config_revision
        )
        runtime.config = updated
        control = getattr(runtime, "control", None)
        if control and control_updates:
            options = control.settings.options.model_copy(update=control_updates)
            control_settings = control.settings.model_copy(update={"options": options})
            await control.update_async(control_settings.model_dump(), control.revision)
        runtime.apply_runtime_config()
        restart_fields = {"network_proxy", "render_concurrency"}
        return {"ok": True, "restart_required": sorted(restart_fields.intersection(changed_fields))}

    @app.get("/api/overview", dependencies=auth)
    async def overview():
        from importlib.metadata import version, PackageNotFoundError
        try:
            installed = version("nonebot-plugin-aawarframe")
        except PackageNotFoundError:
            installed = "开发版本"
        process = getattr(getattr(runtime, "ocr", None), "process", None)
        groups = getattr(getattr(runtime, "control", None), "groups", {})
        return {"groups": len(groups), "version": installed,
                "ocr_running": process is not None and process.returncode is None}

    @app.get("/api/ocr/status", dependencies=auth)
    async def ocr_status():
        process = getattr(getattr(runtime, "ocr", None), "process", None)
        config = getattr(runtime, "config", None)
        interpreter = getattr(config, "aawarframe_ocr_python", None) or sys.executable
        dependency_check = (
            "import importlib.util, json; "
            "print(json.dumps({name: importlib.util.find_spec(name) is not None "
            "for name in ('PIL', 'cv2', 'numpy', 'rapidocr', 'onnxruntime')}))"
        )
        dependencies = None
        interpreter_available = False
        try:
            worker = await asyncio.create_subprocess_exec(
                interpreter, "-I", "-c", dependency_check,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            try:
                output, _ = await asyncio.wait_for(worker.communicate(), timeout=5)
            except asyncio.TimeoutError:
                worker.kill()
                await worker.wait()
                output = b""
            if worker.returncode == 0:
                dependencies = json.loads(output.decode("utf-8"))
                interpreter_available = True
        except (OSError, ValueError, TypeError):
            pass
        models = Path(__file__).parents[1] / "assets" / "ocr"
        return {
            "ocr_running": process is not None and process.returncode is None,
            "ocr_interpreter_available": interpreter_available,
            "ocr_dependencies": dependencies,
            "models": [
                {"name": name, "exists": (models / name).is_file()}
                for name in ("det.onnx", "rec.onnx", "warframe_riven_dict.txt")
            ],
        }

    @app.get("/api/updates", dependencies=auth)
    async def check_updates():
        from importlib.metadata import version, PackageNotFoundError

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
            shared_client = getattr(getattr(runtime, "http", None), "client", None)
            if shared_client is not None:
                response = await shared_client.get(
                    "https://api.github.com/repos/nekox41/nonebot-plugin-aawarframe/releases/latest",
                    headers=headers,
                )
            else:
                # 仅用于隔离测试或非标准 Runtime；正式运行时始终复用带代理的共享客户端。
                async with httpx.AsyncClient(timeout=8.0, headers=headers) as client:
                    response = await client.get(
                        "https://api.github.com/repos/nekox41/nonebot-plugin-aawarframe/releases/latest"
                    )
            if response.status_code == 404:
                value = {
                    "installed_version": installed, "latest_version": None,
                    "update_available": None, "release_url": None,
                    "published_at": None, "release_notes": "",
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

    @app.get("/api/subscriptions", dependencies=auth)
    async def subscriptions():
        store = runtime.subscriptions.store
        items = await asyncio.to_thread(store.all_active)
        return {"items": [
            {"id": item.id, "number": item.number, "bot_id": item.bot_id,
             "group_id": item.group_id, "user_id": item.user_id, "kind": item.kind,
             "label": item.label, "created_at": item.created_at.isoformat()}
            for item in items
        ]}

    @app.delete("/api/subscriptions", dependencies=auth)
    async def delete_subscription(payload: SubscriptionDeleteInput):
        store = runtime.subscriptions.store
        items = await asyncio.to_thread(store.all_active)
        target = next((item for item in items if item.id == payload.subscription_id), None)
        if target is None:
            raise HTTPException(404, "订阅记录不存在")
        removed = await asyncio.to_thread(
            store.remove, target.id, target.bot_id, target.group_id, target.user_id
        )
        return {"ok": removed}

    @app.get("/api/groups", dependencies=auth)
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
                info = {}
                bot = bots.get(bot_id)
                if bot is not None:
                    try:
                        getter = getattr(bot, "get_group_info", None)
                        if callable(getter):
                            if group_id.startswith("qq-group:"):
                                result = await getter(group_id=group_id.removeprefix("qq-group:"))
                            else:
                                result = await getter(group_id=group_id)
                            if hasattr(result, "model_dump"):
                                info = result.model_dump()
                            elif isinstance(result, dict):
                                info = result
                    except Exception as exc:
                        logger.debug("获取群资料失败（%s）：%s", group_id, exc)
                name = str(info.get("group_name") or info.get("groupName") or "").strip()
                # OneBot uses numeric QQ group IDs; the standard QQ group
                # avatar endpoint is available only for those numeric IDs.
                number = group_id if group_id.isdigit() else None
                avatar = (
                    info.get("group_avatar") or info.get("avatar_url") or info.get("avatar")
                )
                if not avatar and number:
                    avatar = f"https://p.qlogo.cn/gh/{number}/{number}/100/"
                cached = {
                    "name": name or (f"QQ群 {number}" if number else ""),
                    "number": number,
                    "avatar": str(avatar) if avatar else None,
                    "checked_at": now,
                }
                cache[key] = cached
            items.append({
                "bot_id": bot_id,
                "group_id": group_id,
                "name": cached["name"],
                "number": cached["number"],
                "avatar": cached["avatar"],
                "enabled": enabled,
            })
        app.state.group_info_cache = cache
        return {"items": items}

    @app.put("/api/groups", dependencies=auth)
    async def update_group(payload: GroupInput):
        if f"{payload.bot_id}/{payload.group_id}" not in runtime.control.groups:
            raise HTTPException(404, "未知群组")
        runtime.control.set_group(payload.bot_id, payload.group_id, payload.enabled)
        return {"ok": True}

    @app.get("/api/status", dependencies=auth)
    async def status():
        domains = []
        total_resources = 0
        for name, domain in getattr(grq, "domains", {}).items():
            resources = getattr(domain, "resources", {})
            count = len(resources)
            enabled = sum(1 for item in resources.values() if getattr(item, "enabled", True))
            total_resources += count
            domains.append({"name": name, "title": getattr(domain, "title", name),
                            "count": count, "enabled": enabled})
        market_index = getattr(grq, "market_index", None)
        if market_index is not None:
            market_resources = getattr(market_index, "resources", {})
            market_count = len(market_resources)
            market_enabled = sum(
                1 for item in market_resources.values() if getattr(item, "enabled", True)
            )
            domains.append({
                "name": "Market", "title": "可交易物品",
                "count": market_count, "enabled": market_enabled,
            })
            total_resources += market_count
        aliases_count = len(await asyncio.to_thread(grq.list_aliases))
        subscriptions = getattr(runtime, "subscriptions", None)
        store = getattr(subscriptions, "store", None)
        subscription_count = len(await asyncio.to_thread(store.all_active)) if store else 0
        control_settings = getattr(getattr(runtime, "control", None), "settings", None)
        command_items = getattr(control_settings, "commands", [])
        enabled_commands = sum(1 for item in command_items if getattr(item, "enabled", False))
        protocols = {}
        bot_count = 0
        try:
            from nonebot import get_bots, get_driver
            driver = get_driver()
            registered = getattr(driver, "_adapters", {})
            adapter_values = registered.values() if isinstance(registered, dict) else registered
            for adapter in adapter_values:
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
        metrics = dict(getattr(renderer, "metrics", {})) if renderer else {}
        return {
            "ok": True, "protocols": list(protocols.values()), "bot_count": bot_count,
            "resources": domains, "resource_count": total_resources,
            "alias_count": aliases_count, "subscription_count": subscription_count,
            "command_count": len(command_items), "enabled_command_count": enabled_commands,
            "renderer": metrics,
        }

    @app.get("/api/previews", dependencies=auth)
    async def previews():
        html_options = {feature: _html_options(override_dir, feature) for feature in _feature_ids()} if override_dir is not None else {}
        items = []
        for key, title, template, description in PREVIEW_CATALOG:
            items.append({
                "id": key,
                "title": title,
                "template": template,
                "description": description,
                "selected_template": selections["templates"].get(key, template),
                "templates": html_options.get(key, []),
                "has_data": True,
            })
        return {"items": items, "html_options": html_options}

    @app.post("/api/previews/capture", dependencies=auth)
    async def capture_previews():
        """Fetch real feature data and persist JSON files under the plugin data directory."""
        if getattr(runtime, "renderer", None) is None:
            raise HTTPException(503, "图片渲染器尚未启动")
        try:
            payloads = await capture_live_previews(runtime)
            data_dir = runtime.config.aawarframe_cache_dir / "render-data"
            data_dir.mkdir(parents=True, exist_ok=True)
            for feature, payload in payloads.items():
                target = data_dir / f"{feature}.json"
                temporary = target.with_suffix(".json.tmp")
                temporary.write_text(
                    json.dumps(payload, ensure_ascii=False, indent=2, default=str) + "\n",
                    encoding="utf-8",
                )
                temporary.chmod(0o600)
                temporary.replace(target)
            return {
                "ok": True,
                "directory": str(data_dir),
                "saved": sorted(payloads),
                "success": sum(item.get("status") in {"ok", "empty"} for item in payloads.values()),
                "errors": sum(item.get("status") == "error" for item in payloads.values()),
                "skipped": sum(item.get("status") == "skipped" for item in payloads.values()),
            }
        except Exception as exc:
            logger.exception("WebUI 真实预览数据采集失败")
            raise HTTPException(503, "真实数据采集失败：" + str(exc)[:160]) from exc

    @app.post("/api/previews", dependencies=auth)
    async def render_preview(payload: PreviewInput):
        if payload.template not in _feature_ids():
            raise HTTPException(404, "找不到此预览项目")
        renderer = getattr(runtime, "renderer", None)
        if renderer is None:
            raise HTTPException(503, "图片渲染器尚未启动")
        try:
            data_file = runtime.config.aawarframe_cache_dir / "render-data" / f"{payload.template}.json"
            if data_file.is_file():
                saved = json.loads(data_file.read_text(encoding="utf-8"))
                if saved.get("renderer_input"):
                    card = Card.model_validate(saved["renderer_input"])
                else:
                    card = get_preview_card(payload.template)
            else:
                card = get_preview_card(payload.template)
            raw_template = renderer.template_source(card)
            rendered_html = renderer.html(card)
            images = await renderer.render(card)
        except Exception as exc:
            logger.exception("管理台固定数据预览失败：%s", payload.template)
            raise HTTPException(503, "预览渲染失败：" + str(exc)[:160]) from exc
        if not images:
            raise HTTPException(503, "渲染器没有返回图片")
        return {
            "template": payload.template,
            "html_template": renderer._template_name(card),
            "raw_template": raw_template,
            "rendered_html": rendered_html,
            "images": [base64.b64encode(image).decode("ascii") for image in images],
            "media_type": "image/webp",
        }

    if override_dir is not None:
        override_dir.mkdir(parents=True, exist_ok=True)
        selection_file = override_dir / "selections.json"
        if selection_file.is_file():
            try:
                loaded = json.loads(selection_file.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    templates = loaded.get("templates")
                    if isinstance(templates, dict):
                        selections["templates"] = templates
            except (OSError, ValueError):
                logger.warning("管理台模板选择配置无法读取，将使用默认配置。")
        html_names = {item["id"] for item in _html_options(override_dir)}
        selections["templates"] = {
            feature: value for feature, value in selections["templates"].items()
            if feature in _feature_ids() and isinstance(value, str) and value in {item["id"] for item in _html_options(override_dir, feature)}
        }
        if getattr(runtime, "renderer", None):
            runtime.renderer.configure_admin_overrides(override_dir)
            runtime.renderer.configure_admin_selections(selections["templates"])

        def persist_selections():
            temporary = selection_file.with_name(selection_file.name + ".tmp")
            temporary.write_text(json.dumps(selections, ensure_ascii=False, indent=2), encoding="utf-8")
            temporary.chmod(0o600)
            temporary.replace(selection_file)

        @app.get("/api/previews/selection", dependencies=auth)
        async def preview_selections():
            return selections

        @app.put("/api/previews/selection", dependencies=auth)
        async def save_preview_selection(payload: PreviewSelectionInput):
            if payload.feature not in _feature_ids():
                raise HTTPException(404, "找不到此预览功能")
            if payload.html_template not in {item["id"] for item in _html_options(override_dir, payload.feature)}:
                raise HTTPException(404, "找不到所选 HTML 模板")
            selections["templates"][payload.feature] = payload.html_template
            persist_selections()
            runtime.renderer.configure_admin_selections(selections["templates"])
            return {"ok": True, "feature": payload.feature,
                    "html_template": payload.html_template}

        @app.get("/api/previews/template", dependencies=auth)
        async def get_feature_template(feature: str, template: str = "default.html"):
            if feature not in _feature_ids():
                raise HTTPException(404, "找不到此功能")
            name = f"html/{feature}/{template}"
            source, override = _editor_paths(name, override_dir)
            selected = override if override.is_file() else source
            content = selected.read_text(encoding="utf-8")
            return {"feature": feature, "template": template, "content": content,
                    "revision": _file_revision(content), "overridden": override.is_file()}

        @app.put("/api/previews/template", dependencies=auth)
        async def save_feature_template(payload: FeatureTemplateInput):
            if payload.feature not in _feature_ids() or "/" in payload.template or not payload.template.endswith(".html"):
                raise HTTPException(422, "模板必须是当前功能目录中的 HTML 文件名")
            name = f"html/{payload.feature}/{payload.template}"
            source, override = _editor_paths(name, override_dir)
            current = override if override.is_file() else source
            if not current.is_file():
                raise HTTPException(404, "模板不存在")
            if not payload.revision or not hmac.compare_digest(_file_revision(current.read_text(encoding="utf-8")), payload.revision):
                raise HTTPException(409, "模板已在其他位置修改，请重新载入后再保存")
            if "{% extends" in payload.content or "{% block " in payload.content:
                raise HTTPException(422, "模板必须是独立完整 HTML，不支持继承")
            try:
                runtime.renderer.environment.from_string(payload.content)
            except TemplateSyntaxError as exc:
                raise HTTPException(422, f"Jinja 模板语法错误：{exc.message}") from exc
            override.parent.mkdir(parents=True, exist_ok=True)
            temporary = override.with_name(override.name + ".tmp")
            temporary.write_text(payload.content, encoding="utf-8")
            temporary.chmod(0o600)
            temporary.replace(override)
            runtime.renderer.configure_admin_overrides(override_dir)
            runtime.renderer.configure_admin_selections(selections["templates"])
            return {"ok": True, "revision": _file_revision(payload.content)}

        @app.post("/api/previews/template", dependencies=auth)
        async def create_feature_template(payload: FeatureTemplateInput):
            if payload.feature not in _feature_ids():
                raise HTTPException(404, "找不到此功能")
            if not re.fullmatch(r"[\\w-]{1,48}\\.html", payload.template):
                raise HTTPException(422, "模板文件名格式无效")
            name = f"html/{payload.feature}/{payload.template}"
            source, override = _editor_paths(name, override_dir)
            if source.exists() or override.exists():
                raise HTTPException(409, "模板文件已存在")
            try:
                runtime.renderer.environment.from_string(payload.content)
            except TemplateSyntaxError as exc:
                raise HTTPException(422, f"Jinja 模板语法错误：{exc.message}") from exc
            override.parent.mkdir(parents=True, exist_ok=True)
            override.write_text(payload.content, encoding="utf-8")
            override.chmod(0o600)
            runtime.renderer.configure_admin_overrides(override_dir)
            return {"ok": True, "template": payload.template, "revision": _file_revision(payload.content)}

        @app.get("/api/editor/schema", dependencies=auth)
        async def editor_schema(feature: str):
            if feature not in _feature_ids():
                raise HTTPException(404, "找不到此功能")
            card = get_preview_card(feature)
            return {
                "feature": feature,
                "data_source": "rendering/preview_data.py",
                "fields": _sample_fields(card, runtime.renderer),
            }

        @app.get("/api/editor/files", dependencies=auth)
        async def editor_files():
            result = []
            for feature in sorted(_feature_ids()):
                for option in _html_options(override_dir, feature):
                    relative = "html/" + option["id"]
                    source, override = _editor_paths(relative, override_dir)
                    content = override.read_text(encoding="utf-8") if override.is_file() else source.read_text(encoding="utf-8")
                    result.append({"name": relative, "feature": feature, "kind": "html",
                                   "overridden": override.is_file(), "revision": _file_revision(content)})
            custom_html = override_dir / "html" / "versions"
            if custom_html.is_dir():
                for path in sorted(custom_html.rglob("*.html")):
                    if path.is_file():
                        content = path.read_text(encoding="utf-8")
                        result.append({
                            "name": "html/" + path.relative_to(override_dir / "html").as_posix(),
                            "kind": "html", "overridden": True, "version": True,
                            "revision": _file_revision(content),
                        })
            standalone_html = override_dir / "html" / "custom"
            if standalone_html.is_dir():
                for path in sorted(standalone_html.glob("*.html")):
                    if path.is_file():
                        content = path.read_text(encoding="utf-8")
                        result.append({
                            "name": "html/custom/" + path.name,
                            "kind": "html", "overridden": True, "custom": True,
                            "revision": _file_revision(content),
                        })
            return {"items": result}

        @app.get("/api/editor/file", dependencies=auth)
        async def editor_file(name: str):
            source, override = _editor_paths(name, override_dir)
            selected = override if override.is_file() else source
            content = selected.read_text(encoding="utf-8")
            return {"name": name, "content": content,
                    "revision": _file_revision(content), "overridden": override.is_file()}

        @app.put("/api/editor/file", dependencies=auth)
        async def save_editor_file(payload: EditorInput):
            if "/versions/" in payload.name:
                raise HTTPException(409, "已保存的 HTML 版本不可覆盖，请另存为新版本。")
            source, override = _editor_paths(payload.name, override_dir)
            current_path = override if override.is_file() else source
            current_content = current_path.read_text(encoding="utf-8")
            if not hmac.compare_digest(_file_revision(current_content), payload.revision):
                raise HTTPException(409, "文件已在其他位置更新，请重新载入后再保存。")
            if "\x00" in payload.content:
                raise HTTPException(400, "文件内容包含无效字符")
            if payload.name.startswith("html/"):
                if "{% extends" in payload.content or "{% block " in payload.content:
                    raise HTTPException(422, "HTML 模板必须是独立完整页面，不支持 extends/block 继承。")
                try:
                    runtime.renderer.environment.from_string(payload.content)
                except TemplateSyntaxError as exc:
                    raise HTTPException(422, f"Jinja 模板语法错误：{exc.message}") from exc
            override.parent.mkdir(parents=True, exist_ok=True)
            temporary = override.with_name(override.name + ".tmp")
            temporary.write_text(payload.content, encoding="utf-8")
            temporary.chmod(0o600)
            temporary.replace(override)
            runtime.renderer.configure_admin_overrides(override_dir)
            runtime.renderer.configure_admin_selections(selections["templates"])
            return {"ok": True, "revision": _file_revision(payload.content), "overridden": True}

        @app.delete("/api/editor/file", dependencies=auth)
        async def delete_editor_file(name: str):
            source, override = _editor_paths(name, override_dir)
            if "/versions/" in name or name.startswith("html/custom/"):
                if not override.is_file():
                    raise HTTPException(404, "自定义文件不存在")
                relative = override.relative_to(override_dir / "html").as_posix()
                override.unlink()
                for feature, selected in list(selections["templates"].items()):
                    if selected == relative:
                        selections["templates"].pop(feature, None)
            elif override.exists():
                override.unlink()
            else:
                raise HTTPException(409, "内置文件不能直接删除；只能删除自定义版本或恢复本地覆盖。")
            persist_selections()
            runtime.renderer.configure_admin_overrides(override_dir)
            runtime.renderer.configure_admin_selections(selections["templates"])
            return {"ok": True, "deleted": True, "selections": selections}

        @app.post("/api/editor/files", dependencies=auth)
        async def create_editor_file(payload: EditorCreateInput):
            if "\x00" in payload.content:
                raise HTTPException(400, "文件内容包含无效字符")
            extension = ".html"
            raw_name = payload.name.strip()
            if raw_name.casefold().endswith(extension):
                raw_name = raw_name[:-len(extension)]
            slug = re.sub(r"[^\w-]+", "-", raw_name.casefold()).strip("-_")[:48]
            if not slug:
                raise HTTPException(422, "文件名必须包含至少一个字母或数字")
            filename = slug + extension
            if payload.kind == "html":
                if "{% extends" in payload.content or "{% block " in payload.content:
                    raise HTTPException(422, "HTML 模板必须是独立完整页面，不支持 extends/block 继承。")
                if "<html" not in payload.content.casefold():
                    raise HTTPException(422, "HTML 模板必须包含完整的 html 文档结构。")
                try:
                    runtime.renderer.environment.from_string(payload.content)
                except TemplateSyntaxError as exc:
                    raise HTTPException(422, f"Jinja 模板语法错误：{exc.message}") from exc
                directory = override_dir / "html" / "custom"
                relative = "html/custom/" + filename
            else:
                raise HTTPException(422, "仅支持创建独立 HTML 模板。")
            target = directory / filename
            if target.exists():
                raise HTTPException(409, "同名文件已存在，请更换文件名。")
            directory.mkdir(parents=True, exist_ok=True)
            temporary = target.with_name(target.name + ".tmp")
            temporary.write_text(payload.content, encoding="utf-8")
            temporary.chmod(0o600)
            temporary.replace(target)
            runtime.renderer.configure_admin_overrides(override_dir)
            runtime.renderer.configure_admin_selections(selections["templates"])
            return {"ok": True, "name": relative, "revision": _file_revision(payload.content)}

        @app.post("/api/editor/versions", dependencies=auth)
        async def create_editor_version(payload: EditorVersionInput):
            if payload.kind == "html" and payload.feature not in _feature_ids():
                raise HTTPException(404, "找不到此功能")
            if "\x00" in payload.content:
                raise HTTPException(400, "文件内容包含无效字符")
            slug = re.sub(r"[^\w-]+", "-", payload.name.casefold()).strip("-_")[:48] or "custom"
            if payload.kind == "html":
                if "{% extends" in payload.content or "{% block " in payload.content:
                    raise HTTPException(422, "HTML 模板必须是独立完整页面，不支持 extends/block 继承。")
                if "<html" not in payload.content.casefold():
                    raise HTTPException(422, "HTML 模板必须包含完整的 html 文档结构。")
                try:
                    runtime.renderer.environment.from_string(payload.content)
                except TemplateSyntaxError as exc:
                    raise HTTPException(422, f"Jinja 模板语法错误：{exc.message}") from exc
                directory = override_dir / "html" / "versions" / payload.feature
                extension = "html"
            else:
                raise HTTPException(422, "仅支持保存 HTML 模板版本。")
            directory.mkdir(parents=True, exist_ok=True)
            target = directory / f"{slug}.{extension}"
            suffix = 2
            while target.exists():
                target = directory / f"{slug}-{suffix}.{extension}"
                suffix += 1
            temporary = target.with_name(target.name + ".tmp")
            temporary.write_text(payload.content, encoding="utf-8")
            temporary.chmod(0o600)
            temporary.replace(target)
            runtime.renderer.configure_admin_overrides(override_dir)
            runtime.renderer.configure_admin_selections(selections["templates"])
            relative = target.relative_to(override_dir).as_posix()
            return {"ok": True, "name": relative, "revision": _file_revision(payload.content)}


    return app


WEBUI_MOUNT_PATH = "/aawarframe"


def register_webui(driver, runtime) -> None:
    """Mount the management UI on NoneBot's existing FastAPI server."""
    driver_type = getattr(driver, "type", None)
    # NoneBot combines the primary server driver and client mixins into a
    # type string such as "fastapi+httpx+websockets". Only the first
    # component identifies the server driver.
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

    directory = runtime.config.aawarframe_cache_dir / "admin"
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    override_dir = directory / "overrides"
    app = create_app(runtime, override_dir=override_dir)
    server_app.mount(WEBUI_MOUNT_PATH, app, name="aawarframe-webui")

    config = getattr(driver, "config", None)
    host = getattr(config, "host", "127.0.0.1")
    port = getattr(config, "port", 8080)
    logger.info("WebUI 已注册到 NoneBot FastAPI Driver：http://%s:%s%s/", host, port, WEBUI_MOUNT_PATH)
