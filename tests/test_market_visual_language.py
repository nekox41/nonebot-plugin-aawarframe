"""Protect visible data and item/quote boundaries across the three chat-image themes."""

from html.parser import HTMLParser
from re import DOTALL, search

import pytest

from nonebot_plugin_aawarframe.rendering.preview_data import get_preview_card
from nonebot_plugin_aawarframe.rendering.renderer import CardRenderer


class TextCollector(HTMLParser):
    def __init__(self):
        super().__init__()
        self.text = []
        self.in_body = False

    def handle_starttag(self, tag, attrs):
        if tag == "body":
            self.in_body = True

    def handle_endtag(self, tag):
        if tag == "body":
            self.in_body = False

    def handle_data(self, data):
        if self.in_body and data.strip():
            self.text.append(data.strip())


@pytest.mark.parametrize("theme", ["lacuna", "relay", "slice"])
def test_static_market_identity_never_reuses_orders(theme):
    renderer = CardRenderer(theme=theme)
    card = get_preview_card("market")
    before = renderer.html(card)
    updated = card.model_copy(deep=True)
    first = updated.market_board.sell[0]
    first.user.name = "新-卖家-订单"
    first.user.status = "online"
    first.platinum = 113
    first.quantity = 56
    updated.market_board.sell.append(first.model_copy(update={"quantity": 14}))

    after = renderer.html(updated)
    header = r'<header class="card__header claude-header">.*?</header>'
    assert search(header, before, flags=DOTALL)[0] == search(header, after, flags=DOTALL)[0]
    assert "新-卖家-订单" not in before and "新-卖家-订单" in after
    assert ">113</strong>" in after and ">56 / 1</td>" in after and "--depth:25.0%" in after
    assert "游戏中" in before and "游戏中" not in after


def test_relic_panel_keeps_zero_unknown_and_probability_scale_distinct():
    card = get_preview_card("relics")
    reward = card.relic_board.rewards[0]
    reward.chances = [None, 0.0, 42.5, 100]
    reward.price = 0
    html = CardRenderer().html(card)
    start = html.index('class="loot-panel"')
    panel = html[start : html.index("</article>", start)]
    assert "—</dd>" in panel and "0%</dd>" in panel
    assert "--chance:42.5%" in panel and "<strong>0</strong><span>白金" in panel
    assert "<img" not in panel
    assert "data:image" not in panel


def test_trend_isolates_real_data_points_from_carry_or_missing_prices():
    card = get_preview_card("trend")
    period = card.trend_board.periods[0]
    renderer = CardRenderer()
    period.points = [period.points[0]]
    html = renderer.html(card)
    assert html.count('class="trend-endpoint"') == 1
    assert html.count('y="382"') == 1
    period.points[0].price = None
    html = renderer.html(card)
    assert 'class="trend-endpoint"' not in html
    assert 'class="trend-price-line"' not in html
    assert 'class="trend-volume-bar"' in html


def test_auction_tags_skip_nonfilters_and_keep_negative_tradeoffs():
    card = get_preview_card("riven_market")
    board = card.riven_market_board
    board.positive_filter = "0 洗直售 · 价格升序"
    board.negative_filter = "不限制负面"
    board.listings[0].rolls = 0
    html = CardRenderer().html(card)
    collector = TextCollector()
    collector.feed(html)
    text = " ".join(collector.text)
    assert "0 洗直售" in text and text.count("0 洗") == 1
    assert "价格升序" not in text and "不限制负面" not in text
    assert "多重射击 +120%" in text and "无负面" in text


def test_grade_tiles_retain_numeric_signs_benchmark_and_costs():
    renderer = CardRenderer()
    card = get_preview_card("riven_analysis")
    html = renderer.html(card)
    assert html.count('<article class="analysis-plate ') == len(card.analysis_entries)
    for entry in card.analysis_entries:
        for value in (entry.name, entry.actual, entry.delta, entry.mean, entry.grade):
            assert value in html
    trader = get_preview_card("void_trader")
    html = renderer.html(trader)
    for group in trader.trader_board.groups:
        for item in group.items:
            assert item.name in html and f"{item.credits:,}" in html and f"{item.ducats:,}" in html
