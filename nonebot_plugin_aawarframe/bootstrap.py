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
from .models.common import Card
from .providers.market import MarketProvider
from .providers.riven_market import RivenMarketProvider
from .providers.rivens import RivenProvider
from .providers.wiki import WikiProvider
from .providers.worldstate import WorldStateProvider
from .rendering.renderer import CardRenderer
from .rendering.reward_art import RewardArtwork
from .services.arbitration import ArbitrationService
from .services.market import MarketService
from .services.relics import RelicService
from .services.riven_analysis import RivenAnalysisService
from .services.riven_detector import ImageCooldownCache
from .services.riven_market import RivenMarketService
from .services.riven_values import RivenValuesService
from .services.rivens import RivenService
from .services.trend import TrendService
from .services.vendor_rotations import VendorRotations
from .services.void_trader import VoidTraderService
from .services.weekly_prewarm import WeeklyPrewarm
from .services.weekly_report import WeeklyReport
from .services.wiki import WikiService
from .services.worldstate import WorldStateService
from .subscriptions import SubscriptionService


class Runtime:
    def __init__(
        self,
        config: Config | RuntimeConfig,
        grq: GameResourceQuery | None = None,
        *,
        wiki_username: str | None = None,
        wiki_password: str | None = None,
        wiki_proxy: str | None = None,
    ):
        if isinstance(config, Config):
            if wiki_username is None:
                wiki_username = config.aawarframe_wiki_username
            if wiki_password is None:
                wiki_password = config.aawarframe_wiki_password
            if wiki_proxy is None:
                wiki_proxy = config.aawarframe_wiki_proxy
            config = RuntimeConfig.from_legacy(config)
        self.config = config
        ensure_offline(config.aawarframe_cache_dir)
        self.grq = grq or GameResourceQuery(config.aawarframe_cache_dir / "registry.sqlite3")
        stored_config, stored_revision = self.grq.read_setting("app_config", None)
        if stored_config is None or stored_config != config.persisted():
            self.config_revision = self.grq.write_setting(
                "app_config", config.persisted(), stored_revision
            )
        else:
            self.config_revision = stored_revision
        configure_grq(self.grq)
        self.arbitration = ArbitrationService(self.grq, config.aawarframe_cache_dir)
        self.control = Control(
            self.grq,
            {"http_timeout": config.aawarframe_http_timeout},
        )
        # app_config 是网络超时的权威来源；缓存 TTL 已固定，不再从旧 Control 配置读取。
        self.control.settings.options.http_timeout = self.config.aawarframe_http_timeout
        self.http = HttpClient(
            30,
            proxy=str(config.aawarframe_network_proxy) if config.aawarframe_network_proxy else None,
            market_queue_path=config.aawarframe_cache_dir / "market-http-queue.sqlite3",
        )
        # 普通 HTTP 请求共用网络代理；Wiki 使用独立客户端，可单独配置代理（如本机 WARP）。
        self.world_http = self.http
        self.world_provider = WorldStateProvider(self.http, config.aawarframe_cache_dir)
        self.images = ItemImages(
            self.http,
            config.aawarframe_cache_dir / "item-art",
            revision=getattr(self.grq, "art_revision", "art-v1"),
        )
        self.market_provider = MarketProvider(
            self.http, config.aawarframe_cache_dir, images=self.images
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
        self.riven_market_provider = RivenMarketProvider(self.http)
        self.riven_market = RivenMarketService(self.riven_market_provider)
        wiki_proxy_value = (wiki_proxy or "").strip() or (
            str(config.aawarframe_network_proxy) if config.aawarframe_network_proxy else None
        )
        self.wiki_http = WikiHttpClient(
            config.aawarframe_http_timeout,
            username=wiki_username,
            password=wiki_password,
            proxy=wiki_proxy_value,
        )
        self.wiki_provider = WikiProvider(self.wiki_http)
        self.wiki = WikiService(self.wiki_provider, config.aawarframe_cache_dir / "wiki.sqlite3")
        self.reward_art = RewardArtwork(
            self.grq, self.images, config.aawarframe_cache_dir / "reward-art"
        )
        self.vendors = VendorRotations(self.http, self.reward_art.localize)
        self.weekly_report = WeeklyReport(
            self.world_provider,
            self.vendors,
            directory=config.aawarframe_cache_dir / "weekly-report",
        )
        self.renderer = CardRenderer(
            config.aawarframe_render_concurrency,
            theme=config.aawarframe_render_theme,
            artwork=self.reward_art,
            weekly_cache_dir=config.aawarframe_cache_dir / "weekly-report" / "images",
        )
        self.weekly_prewarm = WeeklyPrewarm(
            self._query_public_weekly,
            self.renderer.prewarm,
            lambda: self.renderer.theme,
            enabled=config.aawarframe_weekly_prewarm_enabled,
            themes=config.aawarframe_weekly_prewarm_themes,
        )
        self.subscriptions = SubscriptionService(
            config.aawarframe_cache_dir,
            self.world_provider,
            arbitration=self.arbitration,
            market=self.market,
            riven_market=self.riven_market,
            renderer=self.renderer,
        )
        self.control.apply = self.apply_options
        self.apply_options(self.control.settings.options)

    async def _query_public_weekly(self, feature: str) -> Card:
        if feature == "weekly_report":
            return await self.weekly_report.query()
        if feature == "acrithis_shop":
            return await self.vendors.query(feature)
        return await self.world.query(feature)

    def apply_options(self, options):
        self.http.client.timeout = httpx.Timeout(options.http_timeout)
        self.wiki_http.client.timeout = httpx.Timeout(options.http_timeout)
        self.world_provider.cache.ttl = 300
        self.riven_market_provider.cache.ttl = 60

    def apply_runtime_config(self):
        config = self.config
        self.renderer.theme = config.aawarframe_render_theme
        self.weekly_prewarm.configure(
            enabled=config.aawarframe_weekly_prewarm_enabled,
            themes=config.aawarframe_weekly_prewarm_themes,
        )
        self.http.client.timeout = httpx.Timeout(config.aawarframe_http_timeout)
        self.wiki_http.client.timeout = httpx.Timeout(config.aawarframe_http_timeout)
        self.world_provider.cache.ttl = 300
        self.riven_market_provider.cache.ttl = 60

    async def start(self) -> None:
        # Register the WebUI on NoneBot's existing FastAPI server; no second
        # Uvicorn instance or independently managed listening socket is created.
        register_webui(get_driver(), self)
        self.subscriptions.start()
        self.weekly_prewarm.start()
        if self.riven_task is None or self.riven_task.done():
            self.riven_task = asyncio.create_task(self.riven_provider.run_daily())

    async def close(self) -> None:
        logger = logging.getLogger(__name__)

        async def close_async(label, closer):
            try:
                await closer()
            except Exception:
                logger.exception("关闭 %s 失败，继续清理其他资源", label)

        await close_async("周常预热", self.weekly_prewarm.close)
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
            ("周报", self.weekly_report.close),
            ("轮换商店", self.vendors.close),
            ("世界状态服务", self.world_provider.close),
            ("市场服务", self.market_provider.close),
            ("紫卡市场服务", self.riven_market_provider.close),
            ("物品缩略图", self.reward_art.close),
            ("图片服务", self.images.close),
        ):
            try:
                result = closer()
                if asyncio.iscoroutine(result):
                    await result
            except Exception:
                logger.exception("关闭 %s 失败，继续清理其他资源", label)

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
        # 业务运行参数仍以 SQLite 为准；灰机 Wiki 账号密码与独立代理每次启动从 NoneBot 配置读取。
        host_config = get_plugin_config(Config)
        pointer = Path("data/aawarframe/bootstrap.json")
        if pointer.is_file():
            data_dir = resolve_data_dir(Path("data/aawarframe"))
            legacy = Config(aawarframe_cache_dir=data_dir)
        else:
            legacy = host_config
            data_dir = Path(legacy.aawarframe_cache_dir).expanduser().resolve()
            data_dir.mkdir(parents=True, exist_ok=True)
            legacy.aawarframe_cache_dir = data_dir
        ensure_offline(data_dir)
        grq = GameResourceQuery(data_dir / "registry.sqlite3")
        settings = load_runtime_config(grq, legacy)
        _runtime = Runtime(
            settings,
            grq,
            wiki_username=host_config.aawarframe_wiki_username,
            wiki_password=host_config.aawarframe_wiki_password,
            wiki_proxy=host_config.aawarframe_wiki_proxy,
        )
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
