# Desc: 实现 nonebot_plugin_aawarframe 层的 bootstrap 功能。
# Date: 2026-11-15
# Author: Aameow

import asyncio
import logging
from pathlib import Path

import anyio
import httpx
from nonebot import get_driver, get_plugin_config

from .admin.control import Control
from .admin.server import register_webui
from .config import Config, RuntimeConfig, load_runtime_config, resolve_data_dir
from .grq import GameResourceQuery, configure_grq
from .infrastructure.http import HttpClient
from .infrastructure.images import ItemImages
from .infrastructure.riven_ocr import RivenOCR
from .infrastructure.wiki_http import WikiHttpClient
from .initialization.pipeline import ensure_offline
from .providers.market import MarketProvider
from .providers.riven_market import RivenMarketProvider
from .providers.rivens import RivenProvider
from .providers.wiki import WikiProvider
from .providers.worldstate import WorldStateProvider
from .rendering.renderer import CardRenderer
from .services.arbitration import ArbitrationService
from .services.market import MarketService
from .services.relics import RelicService
from .services.riven_market import RivenMarketService
from .services.riven_values import RivenValuesService
from .services.riven_analysis import RivenAnalysisService
from .services.riven_detector import ImageCooldownCache
from .services.rivens import RivenService
from .services.trend import TrendService
from .services.wiki import WikiService
from .services.worldstate import WorldStateService
from .services.void_trader import VoidTraderService
from .subscriptions import SubscriptionService


class Runtime:
    def __init__(self, config: Config | RuntimeConfig, grq: GameResourceQuery | None = None):
        if not isinstance(config, RuntimeConfig):
            config = RuntimeConfig.model_validate(config.model_dump())
        self.config = config
        ensure_offline(config.aawarframe_cache_dir)
        self.grq = grq or GameResourceQuery(config.aawarframe_cache_dir / "registry.sqlite3")
        self.config_revision = self.grq.read_setting("app_config", config.persisted())[1]
        configure_grq(self.grq)
        self.arbitration = ArbitrationService(self.grq, config.aawarframe_cache_dir)
        self.control = Control(
            self.grq,
            {
                "http_timeout": config.aawarframe_http_timeout,
                "worldstate_ttl": config.aawarframe_worldstate_ttl,
                "market_ttl": config.aawarframe_market_ttl,
            },
        )
        # The existing Control options are the established source of truth for
        # HTTP/cache timing; mirror them into the unified config record.
        for field, value in (
            ("aawarframe_http_timeout", self.control.settings.options.http_timeout),
            ("aawarframe_worldstate_ttl", self.control.settings.options.worldstate_ttl),
            ("aawarframe_market_ttl", self.control.settings.options.market_ttl),
        ):
            setattr(self.config, field, value)
        self.config_revision = self.grq.write_setting(
            "app_config", self.config.persisted(), self.config_revision
        )
        self.http = HttpClient(config.aawarframe_http_timeout)
        self.world_http = (
            HttpClient(
                config.aawarframe_http_timeout, proxy=str(config.aawarframe_worldstate_proxy)
            )
            if config.aawarframe_worldstate_proxy
            else self.http
        )
        self.world_provider = WorldStateProvider(
            self.world_http, config.aawarframe_cache_dir, config.aawarframe_worldstate_ttl
        )
        self.images = ItemImages(self.http)
        self.market_provider = MarketProvider(
            self.http, config.aawarframe_cache_dir, config.aawarframe_market_ttl, images=self.images
        )
        self.riven_provider = RivenProvider(self.http, config.aawarframe_cache_dir)
        self.rivens = RivenService(self.riven_provider)
        self.riven_values = RivenValuesService()
        self.ocr = RivenOCR(config.aawarframe_ocr_python)
        self.riven_analysis = RivenAnalysisService(self.ocr)
        self.riven_cooldown = ImageCooldownCache()
        self.riven_task: asyncio.Task[None] | None = None
        self.world = WorldStateService(self.world_provider)
        self.trader = VoidTraderService(self.world_provider)
        self.market = MarketService(self.market_provider)
        self.relics = RelicService(self.market_provider)
        self.trend = TrendService(self.market)
        self.riven_market_provider = RivenMarketProvider(self.http, config.aawarframe_market_ttl)
        self.riven_market = RivenMarketService(self.riven_market_provider)
        self.wiki_http = WikiHttpClient(config.aawarframe_http_timeout)
        self.wiki_provider = WikiProvider(self.wiki_http)
        self.wiki = WikiService(self.wiki_provider, config.aawarframe_cache_dir / "wiki.sqlite3")
        self.renderer = CardRenderer(config.aawarframe_render_concurrency)
        self.subscriptions = SubscriptionService(
            config.aawarframe_cache_dir, self.world_provider,
            arbitration=self.arbitration, market=self.market,
            riven_market=self.riven_market, renderer=self.renderer,
        )
        self.control.apply = self.apply_options
        self.apply_options(self.control.settings.options)

    def apply_options(self, options):
        for http in {self.http, self.world_http, self.wiki_http}:
            http.client.timeout = httpx.Timeout(options.http_timeout)
        self.world_provider.cache.ttl = options.worldstate_ttl
        self.market_provider.cache.ttl = options.market_ttl
        self.riven_market_provider.cache.ttl = options.market_ttl
        self.wiki_provider.cache.ttl = options.wiki_ttl
        self.wiki_http.interval = options.wiki_interval

    def apply_runtime_config(self):
        config = self.config
        for http in {self.http, self.world_http, self.wiki_http}:
            http.client.timeout = httpx.Timeout(config.aawarframe_http_timeout)
        self.world_provider.cache.ttl = config.aawarframe_worldstate_ttl
        self.market_provider.cache.ttl = config.aawarframe_market_ttl
        self.riven_market_provider.cache.ttl = config.aawarframe_market_ttl

    async def start(self) -> None:
        # Register the WebUI on NoneBot's existing FastAPI server; no second
        # Uvicorn instance or independently managed listening socket is created.
        register_webui(get_driver(), self)
        self.subscriptions.start()
        if self.riven_task is None or self.riven_task.done():
            self.riven_task = asyncio.create_task(self.riven_provider.run_daily())

    async def close(self) -> None:
        logger = logging.getLogger(__name__)

        async def close_async(label, closer):
            try:
                await closer()
            except Exception:
                logger.exception("关闭 %s 失败，继续清理其他资源", label)

        await close_async("订阅服务", self.subscriptions.close)

        if self.riven_task is not None:
            self.riven_task.cancel()
            await asyncio.gather(self.riven_task, return_exceptions=True)
            self.riven_task = None

        await close_async("OCR", self.ocr.close)
        for label, closer in (
            ("Wiki 数据库", self.wiki.close),
            ("Wiki 服务", self.wiki_provider.close),
            ("Wiki HTTP", self.wiki_http.close),
            ("渲染器", self.renderer.close),
            ("世界状态服务", self.world_provider.close),
            ("市场服务", self.market_provider.close),
            ("紫卡市场服务", self.riven_market_provider.close),
            ("图片服务", self.images.close),
        ):
            try:
                result = closer()
                if asyncio.iscoroutine(result):
                    await result
            except Exception:
                logger.exception("关闭 %s 失败，继续清理其他资源", label)

        if self.world_http is not self.http:
            await close_async("世界状态 HTTP", self.world_http.close)
        await close_async("HTTP", self.http.close)
        try:
            self.grq.close()
        except Exception:
            logger.exception("关闭 SQLite 注册表失败")
        finally:
            configure_grq(None)



_runtime: Runtime | None = None


def get_runtime() -> Runtime:
    global _runtime
    if _runtime is None:
        pointer = Path("data/aawarframe/bootstrap.json")
        if pointer.is_file():
            # Once the bootstrap pointer exists, do not read plugin environment config.
            data_dir = resolve_data_dir(Path("data/aawarframe"))
            legacy = Config(aawarframe_cache_dir=data_dir)
        else:
            legacy = get_plugin_config(Config)
            data_dir = Path(legacy.aawarframe_cache_dir).expanduser().resolve()
            data_dir.mkdir(parents=True, exist_ok=True)
            legacy.aawarframe_cache_dir = data_dir
        ensure_offline(data_dir)
        grq = GameResourceQuery(data_dir / "registry.sqlite3")
        settings = load_runtime_config(grq, legacy)
        _runtime = Runtime(settings, grq)
    return _runtime


def setup() -> None:
    driver = get_driver()

    @driver.on_startup
    async def startup():
        # Fail before constructing Runtime resources if the configured driver
        # cannot host the required WebUI.
        driver_type = getattr(driver, "type", None)
        if not isinstance(driver_type, str) or driver_type.split("+", 1)[0] != "fastapi":
            raise RuntimeError(
                "AaWarframe WebUI 需要 NoneBot FastAPI Driver。"
                "请执行 nb driver install fastapi，并设置 "
                "DRIVER=~fastapi+~httpx+~websockets。"
            )
        # Runtime.__init__ synchronously restores the verified packaged snapshot;
        # startup must not perform any network acquisition.
        await get_runtime().start()

    @driver.on_shutdown
    async def shutdown():
        global _runtime
        if _runtime is not None:
            # NoneBot force-exit may cancel shutdown callbacks; shield the entire
            # resource teardown so AnyIO cancel scopes unwind in their own task.
            with anyio.CancelScope(shield=True):
                await _runtime.close()
                _runtime = None
