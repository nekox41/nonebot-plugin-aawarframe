# Desc: 通过 htmlrender 渲染并缓存 JPEG 查询卡片。
# Date: 2026-11-19
# Author: Aameow

import asyncio
import json
from collections import deque
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from math import ceil
from pathlib import Path
from time import monotonic, perf_counter

from jinja2 import Environment, FileSystemLoader, StrictUndefined, select_autoescape

from ..infrastructure.cache import AsyncTTLCache
from ..models.common import Card, Snapshot, utcnow
from .charts import trend_chart
from .market_fragments import MarketFragments
from .viewmodels import paginate
from .weekly_cache import WeeklyImages, art_fingerprint

ROOT = Path(__file__).parent
RENDER_CACHE_VERSION = 11
RENDER_WIDTH = 1200
WEEKLY_WIDTH = 1800
THEMES = frozenset({"relay", "lacuna", "slice"})
DEFAULT_THEME = "lacuna"
MAX_IMAGE_BYTES = 20_000_000
JPEG_QUALITY_LEVELS = (92, 86, 80, 74, 70)
VOLATILE_FIELDS = {
    "fetched_at",
    "render_cache_until",
    "remaining",
    "remaining_short",
    "archimedea_remaining",
    "bounty_remaining",
}


def _stable_value(value):
    if isinstance(value, dict):
        return {
            key: _stable_value(item) for key, item in value.items() if key not in VOLATILE_FIELDS
        }
    if isinstance(value, list):
        return [_stable_value(item) for item in value]
    return value


class CardRenderer:
    def __init__(
        self,
        concurrency: int = 2,
        *,
        theme: str = DEFAULT_THEME,
        artwork=None,
        weekly_cache_dir=None,
        now_provider: Callable[[], datetime] = utcnow,
        cache_clock: Callable[[], float] = monotonic,
    ):
        self.theme = theme
        self.artwork = artwork
        self.public_market_cache = AsyncTTLCache[Snapshot](
            300, 0, max_entries=32, clock=cache_clock
        )
        self.weekly_images = WeeklyImages(weekly_cache_dir)
        self.weekly_cache = AsyncTTLCache[Snapshot](604800, 0, max_entries=12, clock=cache_clock)
        self.environment = Environment(
            loader=FileSystemLoader(ROOT / "html"),
            autoescape=select_autoescape(default=True),
            undefined=StrictUndefined,
        )
        self.market_fragments = MarketFragments(self.environment)
        self.environment.globals["theme"] = DEFAULT_THEME
        self.environment.filters["week_open"] = lambda end: end - timedelta(days=7)
        self.environment.filters["beijing"] = lambda value: value.astimezone(
            timezone(timedelta(hours=8))
        )
        # Hashing template files is synchronous filesystem I/O; initialize it
        # lazily in a worker thread on the first cache-key calculation.
        self.asset_fingerprint: str | None = None
        self._asset_fingerprint_lock = asyncio.Lock()
        self.now_provider = now_provider
        self.semaphore = asyncio.Semaphore(concurrency)
        self.cache = AsyncTTLCache[Snapshot](30, 0, max_entries=16, clock=cache_clock)
        self.page_cache = AsyncTTLCache[Snapshot](86400, 0, max_entries=64, clock=cache_clock)
        self.render_count = 0
        self.active_renders = 0
        self.max_concurrent_renders = 0
        self.render_durations: deque[float] = deque(maxlen=512)

    @property
    def theme(self) -> str:
        return self._theme

    @theme.setter
    def theme(self, value: str) -> None:
        if value not in THEMES:
            raise ValueError("Unknown render theme")
        self._theme = value

    def _asset_fingerprint(self) -> str:
        digest = sha256()
        digest.update(str(RENDER_CACHE_VERSION).encode())
        digest.update(art_fingerprint(ROOT))
        root = ROOT / "html"
        if root.exists():
            assets = sorted(
                path
                for path in root.rglob("*")
                if path.is_file() and path.suffix in {".html", ".css"}
            )
            for path in assets:
                digest.update(path.relative_to(root).as_posix().encode())
                digest.update(path.read_bytes())
        return digest.hexdigest()

    async def _get_asset_fingerprint(self) -> str:
        if self.asset_fingerprint is not None:
            return self.asset_fingerprint
        async with self._asset_fingerprint_lock:
            if self.asset_fingerprint is None:
                self.asset_fingerprint = await asyncio.to_thread(self._asset_fingerprint)
        return self.asset_fingerprint

    @property
    def metrics(self) -> dict[str, float | int]:
        caches = (self.cache, self.page_cache)
        hits = sum(cache.hits for cache in caches)
        misses = sum(cache.misses for cache in caches)
        durations = sorted(self.render_durations)
        count = len(durations)
        return {
            "cache_hits": hits,
            "cache_misses": misses,
            "cache_coalesced": sum(cache.coalesced for cache in caches),
            "cache_hit_rate": hits / (hits + misses) if hits + misses else 0.0,
            "render_count": self.render_count,
            "average_render_seconds": sum(durations) / count if count else 0.0,
            "p95_render_seconds": durations[max(0, ceil(count * 0.95) - 1)] if count else 0.0,
            "max_concurrent_renders": self.max_concurrent_renders,
        }

    def _feature_name(self, card: Card) -> str:
        if card.subscription_notice:
            return f"subscription_{card.subscription_notice.kind.value}"
        if card.analysis_mode:
            return "riven_analysis"
        if card.parts_board:
            return "parts"
        if card.relic_board:
            return "relics"
        if card.trend_board:
            return "trend"
        if card.attribute_rows:
            return "attributes"
        if card.command_names:
            return "commands"
        if card.riven_market_board:
            return "riven_market"
        if card.riven_values_board:
            return "riven_values"
        if card.trader_board:
            return "void_trader"
        if card.arbitration_board:
            return "arbitration"
        if card.market_board:
            return "market"
        if card.operation_board:
            kind = card.operation_board.kind
            return kind if kind in {"sortie", "archon", "invasions"} else "sortie"
        if card.weekly_report:
            return "weekly_report"
        if card.vendor_kind:
            return "vendor_rotations"
        if card.weekly_mode:
            return "weekly"
        if card.nightwave_mode:
            return "nightwave"
        if card.archimedea_mode:
            return "archimedea"
        if card.bounty_challenge_mode:
            return "challenge_bounties"
        if card.bounty_mode:
            return "bounties"
        if card.fissure_mode:
            if card.fissure_mode == "steel":
                return "steel_fissures"
            if card.fissure_mode == "railjack":
                return "railjack_fissures"
            return "fissures"
        if card.cycle_items:
            return "cycles"
        return "card"

    def _template_name(self, card: Card) -> str:
        feature = self._feature_name(card)
        return f"{feature}/claude.html"

    def template_context(
        self,
        card: Card,
        page: int | None = None,
        total: int | None = None,
        *,
        theme: str | None = None,
    ) -> dict:
        selected = self.theme if theme is None else theme
        if selected not in THEMES:
            raise ValueError("Unknown render theme")
        board = card.market_board
        sell = [order.platinum / order.per_trade for order in board.sell] if board else []
        buy = [order.platinum / order.per_trade for order in board.buy] if board else []

        def price(value: float) -> str:
            return f"{value:.2f}".rstrip("0").rstrip(".")

        return {
            "theme": selected,
            "market_identity": self.market_fragments.get(selected, card.title, board, card.artwork)
            if board
            else None,
            "market_summary": {
                "sell": price(min(sell)) if sell else None,
                "buy": price(max(buy)) if buy else None,
            },
            "card": card,
            "page": page or card.page_number or 1,
            "total": total or card.total_pages or 1,
            "trend_charts": [(period, trend_chart(period)) for period in card.trend_board.periods]
            if card.trend_board
            else [],
        }

    def template_source(self, card: Card) -> str:
        template = self._template_name(card)
        source, _, _ = self.environment.loader.get_source(self.environment, template)
        return source

    def html(
        self,
        card: Card,
        page: int | None = None,
        total: int | None = None,
        *,
        theme: str | None = None,
    ) -> str:
        template = self._template_name(card)
        return self.environment.get_template(template).render(
            **self.template_context(card, page, total, theme=theme)
        )

    def _deadlines(self, card: Card) -> list[tuple[str, datetime]]:
        deadlines: list[tuple[str, datetime]] = []
        deadlines.extend(
            (f"cycle:{index}", item.expiry)
            for index, item in enumerate(card.cycle_items)
            if item.available
        )
        deadlines.extend(
            (f"fissure:{index}", item.expiry) for index, item in enumerate(card.fissure_items)
        )
        if card.rotation_expiry:
            deadlines.append(("rotation", card.rotation_expiry))
        if card.archimedea_expiry:
            deadlines.append(("archimedea", card.archimedea_expiry))
        if card.bounty_expiry:
            deadlines.append(("bounty", card.bounty_expiry))
        if card.operation_board and card.operation_board.expiry:
            deadlines.append(("operation", card.operation_board.expiry))
        if (
            card.arbitration_board
            and card.arbitration_board.current
            and card.arbitration_board.entries
        ):
            deadlines.append(
                ("arbitration", card.arbitration_board.entries[0].time + timedelta(hours=1))
            )
        if card.render_cache_until:
            deadlines.append(("transition", card.render_cache_until))
        return deadlines

    def _cache_key(
        self,
        card: Card,
        page: int,
        total: int,
        now: datetime,
        theme: str | None = None,
    ) -> str:
        if self.asset_fingerprint is None:
            raise RuntimeError("Template fingerprint has not been initialized")
        data = _stable_value(
            card.model_dump(
                mode="json",
                exclude={"fetched_at", "render_cache_until"},
            )
        )
        buckets = []
        for name, deadline in self._deadlines(card):
            if name in {"rotation", "transition"}:
                continue
            seconds = max(0, ceil((deadline - now).total_seconds()))
            buckets.append((name, ceil(seconds / 10)))
        payload = {
            "renderer": self.asset_fingerprint,
            "theme": theme if theme is not None else self.theme,
            "template": self._template_name(card),
            "page": page,
            "total": total,
            "fetched_at_minute": 0
            if card.weekly_report or card.market_board
            else int(card.fetched_at.timestamp() // 60),
            "time_buckets": buckets,
            "card": data,
        }
        encoded = json.dumps(
            payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
        return sha256(encoded).hexdigest()

    def _cache_ttl(self, cache: AsyncTTLCache, card: Card, now: datetime) -> float:
        deadlines = [deadline for _, deadline in self._deadlines(card)]
        if any(deadline <= now for deadline in deadlines):
            return 0.0
        future = [(deadline - now).total_seconds() for deadline in deadlines]
        return min(cache.ttl, min(future)) if future else cache.ttl

    @staticmethod
    def _pages(card: Card) -> list[Card]:
        # 显式分页和专用卡片各渲染一张图片，保留任务顺序与完整信息。
        single_page = (
            card.subscription_notice
            or card.analysis_mode
            or card.relic_board
            or card.trend_board
            or card.attribute_rows
            or card.command_names
            or card.riven_market_board
            or card.riven_values_board
            or card.page_number is not None
            or card.cycle_items
            or card.bounty_mode
            or card.archimedea_mode
            or card.nightwave_mode
            or card.vendor_kind
            or card.weekly_report
            or card.weekly_mode
            or card.market_board
            or card.arbitration_board
            or card.trader_board
        )
        return [card] if single_page else paginate(card)

    async def render(self, card: Card) -> list[bytes]:
        # Pagination and model copies can be sizeable for large result sets.
        # Keep them, along with cache-key serialization and template I/O,
        # outside the NoneBot event loop.
        theme = self.theme  # One snapshot per render, including its cache key.
        pages = await asyncio.to_thread(self._pages, card)
        await self._get_asset_fingerprint()
        images = []
        for index, page in enumerate(pages, 1):
            page_number = page.page_number or index
            total_pages = page.total_pages or len(pages)
            now = self.now_provider()
            key = await asyncio.to_thread(
                self._cache_key, page, page_number, total_pages, now, theme
            )

            full_art = [True]

            async def load(
                current_page=page,
                current_page_number=page_number,
                current_total=total_pages,
                cache_key=key,
            ):
                started = perf_counter()
                async with self.semaphore:
                    self.active_renders += 1
                    self.max_concurrent_renders = max(
                        self.max_concurrent_renders, self.active_renders
                    )
                    try:
                        # A cache hit never renders Jinja templates. Template
                        # loading, chart generation, and HTML serialization
                        # are CPU/filesystem work, so run them in a worker.
                        if self.artwork is not None:
                            artwork = await self.artwork.collect(current_page)
                            if current_page.weekly_report:
                                full_art[0] = all(name in artwork for name in current_page.art_keys)
                            current_page = current_page.model_copy(update={"artwork": artwork})
                        document = await asyncio.to_thread(
                            self.html,
                            current_page,
                            current_page_number,
                            current_total,
                            theme=theme,
                        )
                        # 唯一截图入口；延迟导入使解析器与业务测试无需启动浏览器。
                        from nonebot_plugin_htmlrender import render_html

                        width = WEEKLY_WIDTH if current_page.weekly_report else RENDER_WIDTH
                        for quality in JPEG_QUALITY_LEVELS:
                            image = await render_html(
                                document,
                                width=width,
                                height=None,
                                device_pixel_ratio=1,
                                image_format="jpeg",
                                quality=quality,
                                timeout_seconds=30,
                            )
                            jpeg = bytes(image)
                            if len(jpeg) < MAX_IMAGE_BYTES:
                                return Snapshot(data=jpeg, source=cache_key)
                        raise RuntimeError(
                            "JPEG image exceeds the 20 MB QQ upload limit "
                            "even at the minimum supported quality"
                        )

                    finally:
                        self.active_renders -= 1
                        self.render_count += 1
                        self.render_durations.append(perf_counter() - started)

            cache = self.page_cache if card.page_number is not None else self.cache
            if page.market_board:
                # Only public order visuals; rendered key contains all changing order fields.
                cache = self.public_market_cache
            loader = load
            if page.weekly_report and page.rotation_expiry:
                cache = self.weekly_cache

                async def weekly_load(current=page, cache_key=key, generate=load):
                    complete = current.render_cache_until == current.rotation_expiry
                    expiry = current.rotation_expiry
                    if complete and self.now_provider() < expiry:
                        saved = await asyncio.to_thread(
                            self.weekly_images.read, expiry, theme, cache_key
                        )
                        if saved is not None:
                            return Snapshot(data=saved, source=cache_key)
                    snapshot = await generate()
                    if complete and full_art[0] and self.now_provider() < expiry:
                        await asyncio.to_thread(
                            self.weekly_images.save, expiry, theme, cache_key, snapshot.data
                        )
                    return snapshot

                loader = weekly_load
            images.append(
                (
                    await cache.get(
                        key,
                        loader,
                        ttl=lambda: min(
                            self._cache_ttl(cache, page, self.now_provider()),
                            cache.ttl if full_art[0] else 180,
                        ),
                    )
                ).data
            )
        return images

    async def close(self) -> None:
        await self.cache.close()
        await self.page_cache.close()
        await self.weekly_cache.close()
        await self.public_market_cache.close()
