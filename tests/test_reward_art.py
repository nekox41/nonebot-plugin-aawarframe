import base64
import io

from PIL import Image

from nonebot_plugin_aawarframe.models.common import Card, Section
from nonebot_plugin_aawarframe.rendering.renderer import CardRenderer
from nonebot_plugin_aawarframe.rendering.reward_art import (
    MAX_PER_PAGE,
    RewardArtwork,
    item_keys,
    thumbnail,
)


def test_card_never_hotlinks_art_or_shows_broken_image():
    c = Card(
        vendor_kind="tenet_exchange",
        title="信条兑换",
        source="test",
        sections=[
            Section(
                title="",
                columns=["武器", "元素", "加成", "堕落全息密钥"],
                rows=[["信条武器", "毒素", "60%", "40"]],
            )
        ],
    )
    for source, should in (
        ("https://wrong.example/x.png", False),
        ("data:image/webp;base64,QQ==", True),
    ):
        c.artwork = {"信条武器": source}
        for theme in ["lacuna", "slice", "relay"]:
            html = CardRenderer().html(c, theme=theme)
            assert ('<img class="item-art"' in html) == should
            assert 'src="https:' not in html and "信条武器" in html and "60%" in html


def test_disk_cache_uses_valid_image_and_offline_fallback(tmp_path):
    buf = io.BytesIO()
    Image.new("RGBA", (300, 180), (255, 0, 0, 128)).save(buf, "PNG")
    uri = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()
    data = thumbnail(uri)
    assert Image.open(io.BytesIO(data)).size == (112, 67)
    a = RewardArtwork(None, None, tmp_path)
    p = tmp_path / "a.webp"
    a._save(p, data)
    assert a._read(p) == data
    assert not thumbnail("https://example.test")
    c = Card(
        title="x",
        source="test",
        sections=[
            Section(
                title="",
                columns=["奖励", "价格"],
                rows=[[f"r{i}", "1"] for i in range(MAX_PER_PAGE + 50)],
            )
        ],
    )
    assert len(item_keys(c)) == MAX_PER_PAGE


async def test_packaged_starter_art_needs_no_disk_cache_or_network(tmp_path):
    from types import SimpleNamespace

    from nonebot_plugin_aawarframe.rendering.reward_art import starter_images

    meta = SimpleNamespace(metadata={"imageName": "TenetFerrox.png"})
    grq = SimpleNamespace(
        domains={"Items": SimpleNamespace(names={"tenetferrox": {"id"}})}, get=lambda *_: meta
    )
    # Stable reference rather than fuzzy-name guessing; network would raise.
    c = Card(title="test", source="test", art_keys={"信条·铁晶磁轨炮": "/Lotus/Weapons/query"})
    a = RewardArtwork(grq, None, tmp_path)
    result = await a.collect(c)
    assert 30 <= len(starter_images()) <= 120
    assert result["信条·铁晶磁轨炮"].startswith("data:image/webp;base64,")
    assert not list(tmp_path.iterdir())
