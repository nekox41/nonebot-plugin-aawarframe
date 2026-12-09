# Desc: 通过 htmlrender 渲染并缓存 WebP 查询卡片。
# Date: 2026-11-19
# Author: Aameow

import asyncio
import base64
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
from .viewmodels import paginate

ROOT = Path(__file__).parent
RENDER_CACHE_VERSION = 7
RENDER_WIDTH = 1200
DEFAULT_DATA_FONT = 28
MAX_WEBP_BYTES = 20_000_000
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
            key: _stable_value(item)
            for key, item in value.items()
            if key not in VOLATILE_FIELDS
        }
    if isinstance(value, list):
        return [_stable_value(item) for item in value]
    return value


class CardRenderer:
    def __init__(
        self,
        concurrency: int = 2,
        *,
        now_provider: Callable[[], datetime] = utcnow,
        cache_clock: Callable[[], float] = monotonic,
    ):
        self.environment = Environment(
            loader=FileSystemLoader(ROOT / "html"),
            autoescape=select_autoescape(default=True),
            undefined=StrictUndefined,
        )
        self.environment.filters["beijing"] = lambda value: value.astimezone(
            timezone(timedelta(hours=8))
        )
        self.asset_fingerprint = self._asset_fingerprint()
        self.now_provider = now_provider
        self.semaphore = asyncio.Semaphore(concurrency)
        self.cache = AsyncTTLCache[Snapshot](30, 0, max_entries=16, clock=cache_clock)
        self.page_cache = AsyncTTLCache[Snapshot](86400, 0, max_entries=64, clock=cache_clock)
        self.render_count = 0
        self.active_renders = 0
        self.max_concurrent_renders = 0
        self.render_durations: deque[float] = deque(maxlen=512)

    def _asset_fingerprint(self) -> str:
        digest = sha256()
        digest.update(str(RENDER_CACHE_VERSION).encode())
        root = ROOT / "html"
        if root.exists():
            for path in sorted(root.rglob("*.html")):
                if path.is_file():
                    digest.update(path.relative_to(root).as_posix().encode())
                    digest.update(path.read_bytes())
        return digest.hexdigest()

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
        return f"{feature}/default.html"

    def template_context(
        self, card: Card, page: int | None = None, total: int | None = None
    ) -> dict:
        return {
            "card": card,
            "page": page or card.page_number or 1,
            "total": total or card.total_pages or 1,
            "trend_charts": [
                (period, trend_chart(period)) for period in card.trend_board.periods
            ] if card.trend_board else [],
        }

    def template_source(self, card: Card) -> str:
        template = self._template_name(card)
        source, _, _ = self.environment.loader.get_source(self.environment, template)
        return source

    def html(self, card: Card, page: int | None = None, total: int | None = None) -> str:
        template = self._template_name(card)
        document = self.environment.get_template(template).render(
            **self.template_context(card, page, total)
        )
        # Keep a predictable readable layout without opening a second browser
        # page to measure and rewrite the document.
        layout = (
            f"<style>:root{{--data-font:{DEFAULT_DATA_FONT}px}}"
            f"body.compact-page{{width:{RENDER_WIDTH}px}}</style>"
        )
        return document.replace("</head>", f"{layout}</head>", 1)

    def _deadlines(self, card: Card) -> list[tuple[str, datetime]]:
        deadlines: list[tuple[str, datetime]] = []
        deadlines.extend(
            (f"cycle:{index}", item.expiry)
            for index, item in enumerate(card.cycle_items)
            if item.available
        )
        deadlines.extend(
            (f"fissure:{index}", item.expiry)
            for index, item in enumerate(card.fissure_items)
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

    def _cache_key(self, card: Card, page: int, total: int, now: datetime) -> str:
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
            "template": self._template_name(card),
            "page": page,
            "total": total,
            "fetched_at_minute": int(card.fetched_at.timestamp() // 60),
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

    async def render(self, card: Card) -> list[bytes]:
        # 显式分页和专用卡片各渲染一张图片，保留任务顺序与完整信息。
        single_page = (
            card.analysis_mode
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
            or card.weekly_mode
            or card.market_board
            or card.arbitration_board
            or card.trader_board
        )
        pages = [card] if single_page else paginate(card)
        images = []
        for index, page in enumerate(pages, 1):
            page_number = page.page_number or index
            total_pages = page.total_pages or len(pages)
            html = self.html(page, page_number, total_pages)
            now = self.now_provider()
            key = self._cache_key(page, page_number, total_pages, now)

            async def load(document=html, cache_key=key):
                started = perf_counter()
                async with self.semaphore:
                    self.active_renders += 1
                    self.max_concurrent_renders = max(
                        self.max_concurrent_renders, self.active_renders
                    )
                    try:
                        # 唯一截图入口；延迟导入使解析器与业务测试无需启动浏览器。
                        from nonebot_plugin_htmlrender import render_html

                        image = await render_html(
                            document,
                            width=RENDER_WIDTH,
                            height=None,
                            device_pixel_ratio=1,
                            image_format="png",
                            timeout_seconds=30,
                        )
                        webp = await self._encode_webp(bytes(image))
                        return Snapshot(data=webp, source=cache_key)
                    finally:
                        self.active_renders -= 1
                        self.render_count += 1
                        self.render_durations.append(perf_counter() - started)

            cache = self.page_cache if card.page_number is not None else self.cache
            images.append(
                (
                    await cache.get(
                        key,
                        load,
                        ttl=lambda: self._cache_ttl(cache, page, self.now_provider()),
                    )
                ).data
            )
        return images

    async def _encode_webp(self, image: bytes) -> bytes:
        try:
            from io import BytesIO

            from PIL import Image

            with Image.open(BytesIO(image)) as source:
                encoded_image = source.copy()
                quality = 94
                while True:
                    output = BytesIO()
                    encoded_image.save(
                        output,
                        format="WEBP",
                        quality=quality,
                        method=4,
                    )
                    webp = output.getvalue()
                    if len(webp) < MAX_WEBP_BYTES:
                        return webp
                    if quality > 70:
                        quality = max(70, quality - 6)
                        continue

                    # Only reduce pixel dimensions when quality reduction is
                    # insufficient to meet QQ's 20 MB soft upload limit.
                    scale = min(0.9, (MAX_WEBP_BYTES / len(webp)) ** 0.5 * 0.95)
                    width = max(1, int(encoded_image.width * scale))
                    height = max(1, int(encoded_image.height * scale))
                    if (width, height) == encoded_image.size:
                        raise RuntimeError("WebP image exceeds the 20 MB upload limit")
                    encoded_image = encoded_image.resize(
                        (width, height),
                        Image.Resampling.LANCZOS,
                    )
                    quality = 82
        except ImportError:
            pass
        # 未安装 Pillow 时回退到 Chromium canvas 编码 WebP。
        from nonebot_plugin_htmlrender import get_default_application

        async with get_default_application().extensions.playwright.page() as page:
            encoded = await page.evaluate(
                """async (payload) => {
                    const image = new Image();
                    image.src = 'data:image/png;base64,' + payload;
                    await image.decode();
                    const canvas = document.createElement('canvas');
                    const scale = Math.min(1, 2000 / image.naturalWidth, 2000 / image.naturalHeight);
                    canvas.width = Math.max(1, Math.floor(image.naturalWidth * scale));
                    canvas.height = Math.max(1, Math.floor(image.naturalHeight * scale));
                    canvas.getContext('2d').drawImage(image, 0, 0, canvas.width, canvas.height);
                    const result = canvas.toDataURL('image/webp', 0.94);
                    if (!result.startsWith('data:image/webp;base64,')) {
                        throw new Error('WebP encoding is not supported');
                    }
                    return result.split(',')[1];
                }""",
                base64.b64encode(image).decode("ascii"),
            )
        webp = base64.b64decode(encoded, validate=True)
        if len(webp) >= MAX_WEBP_BYTES:
            raise RuntimeError("WebP image exceeds the 20 MB upload limit")
        return webp

    async def close(self) -> None:
        await self.cache.close()
        await self.page_cache.close()
