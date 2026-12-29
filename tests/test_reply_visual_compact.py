from nonebot_plugin_aawarframe.rendering.preview_data import get_preview_card
from nonebot_plugin_aawarframe.rendering.renderer import CardRenderer


def test_market_fallback_keeps_prices_without_item_description():
    card = get_preview_card("market")
    card.market_board.description = "常规物品描述不应占据行情位置"
    order = card.market_board.sell[0]
    order.user = None
    order.rank = card.market_board.rank
    text = card.text()
    assert card.market_board.description not in text
    assert "单价" in text and "总价" in text and "白金" in text
    assert text.count("等级：") == 1


def test_bounty_caption_is_not_rendered_as_routine_explanation():
    card = get_preview_card("bounties")
    card.bounty_items[0].reward_caption = "不含额外奖励次数"
    html = CardRenderer().html(card)
    assert card.bounty_items[0].reward_caption not in html
    assert "阶段 1" in html and "稀有部件蓝图" in html
