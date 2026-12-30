"""Render every feature using synthetic offline fixtures; no upstream/QQ access."""

from __future__ import annotations

import argparse
import asyncio
import io
import json
import sys
from pathlib import Path

import nonebot
from PIL import Image
from playwright.async_api import async_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--chromium", type=Path, default=None)
    args = parser.parse_args()
    output = args.output
    output.mkdir(parents=True, exist_ok=True)
    nonebot.init(driver="~none", render={"provider": "playwright", "startup": "off"})
    assert nonebot.load_plugin("nonebot_plugin_aawarframe") is not None
    from nonebot_plugin_aawarframe.models.common import Card, Section
    from nonebot_plugin_aawarframe.rendering.preview_data import (
        FISSURE_PREVIEW_MODES,
        PREVIEW_CARDS,
        get_preview_card,
    )
    from nonebot_plugin_aawarframe.rendering.renderer import (
        MAX_IMAGE_BYTES,
        RENDER_WIDTH,
        THEMES,
        CardRenderer,
    )

    # Exercise the actual feature routing and template context, not duplicate mock markup.
    fixtures = {
        key: get_preview_card(key)
        for key in sorted(set(PREVIEW_CARDS) | set(FISSURE_PREVIEW_MODES))
    }
    fixtures["riven_ranking"] = Card(
        title="未洗紫卡中位价排行",
        source="synthetic smoke fixture",
        page_number=1,
        total_pages=12,
        sections=[
            Section(
                title="PC 周成交 · 白金",
                columns=["排名", "武器", "中位价↓", "均价", "热度（相对）"],
                rows=[
                    [str(i + 1), name, str(value), str(value + 3), str(heat)]
                    for i, (name, value, heat) in enumerate(
                        [
                            ("陶瓷匕首", 650, 56),
                            ("托里德", 620, 87),
                            ("拉托", 480, 32),
                            ("伯斯顿", 415, 55),
                            ("拉特昂", 390, 42),
                            ("海克", 318, 19),
                            ("食人女魔", 280, 25),
                            ("卡拉克", 249, 16),
                            ("索玛", 220, 18),
                            ("格拉姆", 189, 12),
                        ]
                    )
                ],
            )
        ],
    )
    fixtures["long_text"] = Card(
        title="极长本地化名称测试：模拟业务结果",
        source="synthetic fixture",
        sections=[
            Section(
                title="长文本",
                columns=["名称", "说明", "价格"],
                rows=[
                    ["极长中文武器名称" * 4, "附加任务详细信息" * 18, "12,345 白金"],
                    ["LONG_UNBROKEN_IDENTIFIER_" * 6, "无数据", "—"],
                ],
            )
        ],
    )
    fixtures["market_empty"] = fixtures["market"].model_copy(deep=True)
    fixtures["market_empty"].market_board.sell = []
    fixtures["market_empty"].market_board.buy = []
    fixtures["market_empty"].stale = True
    long_market = fixtures["market"].model_copy(deep=True)
    if long_market.market_board.sell and long_market.market_board.sell[0].user:
        long_market.market_board.sell[0].user.name = "LONG_UNBROKEN_PLAYER_NAME_" * 4
    fixtures["market_long_player"] = long_market
    renderer = CardRenderer()
    results = []
    async with async_playwright() as pw:
        launch = {"args": ["--no-sandbox", "--disable-dev-shm-usage"]}
        if args.chromium:
            launch["executable_path"] = str(args.chromium)
        browser = await pw.chromium.launch(**launch)
        page = await browser.new_page(
            viewport={"width": RENDER_WIDTH, "height": 600}, device_scale_factor=1
        )
        for theme in sorted(THEMES):
            for feature, card in fixtures.items():
                # Use the same viewport as the real screenshot path (including
                # the two fissure widths and wide public weekly poster).
                expected_width = renderer.render_width(card)
                await page.set_viewport_size({"width": expected_width, "height": 600})
                doc = renderer.html(card, theme=theme)
                await page.set_content(doc, wait_until="load")
                await page.evaluate("document.fonts.ready")
                geometry = await page.evaluate("""() => {
                    const root = document.body, card = document.querySelector('main.card');
                    const r=card.getBoundingClientRect();
                    const over=[...card.querySelectorAll('*')].filter(el=>{
                        if (el instanceof SVGElement) return false;
                        let q=el.getBoundingClientRect();
                        return q.width>0&&q.height>0&&(q.right>r.right+1||q.left<r.left-1||q.bottom>r.bottom+1)
                    }).slice(0,6).map(e=>[String(e.className),e.textContent.slice(0,45)]);
                    let fissureColumnsAligned = null;
                    if (card.classList.contains("fs-card--overview")) {
                        const normal = card.querySelector(".fs-panel--normal .fs-row");
                        const steel = card.querySelector(".fs-panel--steel .fs-row");
                        const storms = card.querySelectorAll(".fs-panel--railjack .fs-list--2col .fs-row");
                        if (normal && steel && storms.length >= 2) {
                            const n = normal.getBoundingClientRect(), s = steel.getBoundingClientRect();
                            const left = storms[0].getBoundingClientRect(), right = storms[1].getBoundingClientRect();
                            const aligned = (a, b) => Math.abs(a.left-b.left) <= 1 && Math.abs(a.width-b.width) <= 1;
                            fissureColumnsAligned = aligned(n, left) && aligned(s, right);
                        }
                    }
                    return {width:root.scrollWidth,height:root.scrollHeight,over,fissureColumnsAligned};
                }""")
                assert geometry["width"] == expected_width, (theme, feature, geometry)
                assert not geometry["over"], (theme, feature, geometry)
                if card.fissure_mode == "all":
                    assert geometry["fissureColumnsAligned"] is True, (theme, feature, geometry)
                data = await page.locator("main.card").screenshot(type="jpeg", quality=92)
                image = Image.open(io.BytesIO(data))
                assert image.width == expected_width and len(data) < MAX_IMAGE_BYTES, (
                    theme,
                    feature,
                    image.size,
                    len(data),
                )
                # QQ preview proportional to 350-400px; deliver actual 350 and 400 widths.
                path = output / (theme + "-" + feature + ".jpg")
                path.write_bytes(data)
                for width in (350, 400):
                    scaled = image.resize(
                        (width, round(image.height * width / image.width)), Image.Resampling.LANCZOS
                    )
                    scaled.save(output / (theme + "-" + feature + f"-phone{width}.jpg"), quality=92)
                results.append(
                    {
                        "theme": theme,
                        "feature": feature,
                        "width": image.width,
                        "height": image.height,
                        "bytes": len(data),
                    }
                )
                print(theme, feature, image.size, len(data), flush=True)
        await browser.close()
    await renderer.close()
    (output / "results.json").write_text(
        json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(len(results), "JPEG cases verified")


if __name__ == "__main__":
    asyncio.run(main())
