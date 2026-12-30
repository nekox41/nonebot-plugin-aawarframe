"""Compare full document and dynamic subtree rendering in one warm Chromium page.

This is an offline engineering benchmark, not a production page pool.
It uses the actual CardRenderer template, bundled game art and synthetic orders.
"""

from __future__ import annotations

import argparse
import asyncio
import io
import json
import statistics
import sys
from collections.abc import Awaitable, Callable
from pathlib import Path
from time import perf_counter
from typing import TYPE_CHECKING

import nonebot
from PIL import Image, ImageChops, ImageStat
from playwright.async_api import Page, async_playwright

if TYPE_CHECKING:
    from nonebot_plugin_aawarframe.models.common import Card

ROOT = Path(__file__).resolve().parents[1]
WIDTH = 1200
QUALITY = 92
THEMES = ("lacuna", "relay", "slice")
CASES = 4
THUMBNAILS = ROOT / "nonebot_plugin_aawarframe/rendering/weekly-art.json"


def fixture(n: int, image_uri: str) -> Card:
    from nonebot_plugin_aawarframe.rendering.preview_data import get_preview_card

    card = get_preview_card("market").model_copy(deep=True)
    card.title = "Nekros 示例"
    board = card.market_board
    assert board is not None
    board.name = "Nekros"
    board.image = image_uri
    sell = board.sell[0]
    buy = board.buy[0]
    board.sell = [sell.model_copy(deep=True) for _ in range(n % 6)]
    board.buy = [buy.model_copy(deep=True) for _ in range(n % 4)]
    for index, order in enumerate(board.sell + board.buy):
        order.platinum += n * 17 + index
        order.quantity += n + index
        assert order.user is not None
        order.user.name = f"Fixture-{n}-{index}" + ("VeryLongName" * 4 if n % 3 == 2 else "")
    card.stale = n % 5 == 1
    return card


def dynamic_fragment(document: str) -> str:
    # The benchmark uses a single-page market card with one content wrapper
    # and no footer. Fail on template shape changes rather than accidentally
    # timing a wrong DOM subtree. Do not reuse delimiter parsing in production.
    marker = '<div class="card__content">'
    if document.count(marker) != 1:
        raise ValueError("Market benchmark requires one card content wrapper")
    body = document.split(marker, 1)[1].rsplit("</main>", 1)[0]
    fragment, outer_close, following = body.rpartition("</div>")
    if not outer_close or following.strip():
        raise ValueError("Market benchmark requires a single page without footer")
    return fragment


async def prepare(page: Page, document: str) -> None:
    await page.set_content(document, wait_until="load")
    await page.evaluate("document.fonts.ready")


async def update(page: Page, document: str) -> None:
    await page.evaluate(
        "(fragment) => {document.querySelector('.card__content').innerHTML=fragment;}",
        dynamic_fragment(document),
    )
    await page.evaluate("document.fonts.ready")


async def capture(page: Page) -> bytes:
    return await page.screenshot(full_page=True, type="jpeg", quality=QUALITY)


async def timed(
    page: Page, operation: Callable[[Page, str], Awaitable[None]], document: str
) -> tuple[bytes, float]:
    start = perf_counter()
    await operation(page, document)
    image = await capture(page)
    return image, (perf_counter() - start) * 1000


def compare(full: bytes, hot: bytes) -> dict:
    full_image = Image.open(io.BytesIO(full)).convert("RGB")
    hot_image = Image.open(io.BytesIO(hot)).convert("RGB")
    mae = (
        sum(ImageStat.Stat(ImageChops.difference(full_image, hot_image)).mean) / 3
        if full_image.size == hot_image.size
        else None
    )
    return {
        "equal_jpeg": full == hot,
        "mae": mae,
        "full_size": full_image.size,
        "hot_size": hot_image.size,
        "jpeg_bytes": len(hot),
    }


async def benchmark(args: argparse.Namespace) -> None:
    sys.path.insert(0, str(ROOT))
    nonebot.init(driver="~none", render={"provider": "playwright", "startup": "off"})
    assert nonebot.load_plugin("nonebot_plugin_aawarframe") is not None

    from nonebot_plugin_aawarframe.rendering.renderer import CardRenderer

    thumb = json.loads(THUMBNAILS.read_text(encoding="utf-8"))["thumbs"]["Nekros"]
    image_uri = "data:image/webp;base64," + thumb
    args.output.mkdir(parents=True, exist_ok=True)
    results_path = args.output / "results.json"
    results = []
    renderer = CardRenderer()
    try:
        async with async_playwright() as pw:
            launch = {
                "args": [
                    "--no-sandbox",
                    "--disable-dev-shm-usage",
                    "--renderer-process-limit=2",
                ]
            }
            if args.chromium:
                launch["executable_path"] = str(args.chromium)
            browser = await pw.chromium.launch(**launch)
            try:
                page = await browser.new_page(
                    viewport={"width": WIDTH, "height": 10}, device_scale_factor=1
                )
                for theme in THEMES:
                    initial = renderer.html(fixture(0, image_uri), theme=theme)
                    await prepare(page, initial)
                    await capture(page)
                    for n in range(1, CASES + 1):
                        document = renderer.html(fixture(n, image_uri), theme=theme)
                        # Alternate trial order to reduce scheduling bias. On
                        # hot trials the prior content must be different.
                        if n % 2:
                            full, full_ms = await timed(page, prepare, document)
                            await update(page, initial)
                            hot, hot_ms = await timed(page, update, document)
                        else:
                            hot, hot_ms = await timed(page, update, document)
                            full, full_ms = await timed(page, prepare, document)
                        row = {
                            "theme": theme,
                            "n": n,
                            "full_ms": round(full_ms, 2),
                            "hot_ms": round(hot_ms, 2),
                            **compare(full, hot),
                        }
                        results.append(row)
                        print(row, flush=True)
                        results_path.write_text(json.dumps(results, indent=2), encoding="utf-8")
            finally:
                await browser.close()
    finally:
        await renderer.close()

    for theme in THEMES:
        rows = [row for row in results if row["theme"] == theme]
        full_ms = statistics.median(row["full_ms"] for row in rows)
        hot_ms = statistics.median(row["hot_ms"] for row in rows)
        equal = sum(row["equal_jpeg"] for row in rows)
        print(
            f"{theme}: median {full_ms:.2f} -> {hot_ms:.2f} ms; byte-identical {equal}/{len(rows)}",
            flush=True,
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--chromium", type=Path, help="Optional executable; default: Playwright-managed Chromium"
    )
    parser.add_argument(
        "--output", type=Path, required=True, help="Directory for per-case results.json"
    )
    asyncio.run(benchmark(parser.parse_args()))


if __name__ == "__main__":
    main()
