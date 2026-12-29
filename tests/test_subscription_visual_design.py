"""Presentation regression: independently identifiable choices, modifiers and alerts."""

import pytest

from nonebot_plugin_aawarframe.models.common import Card, Section
from nonebot_plugin_aawarframe.rendering.preview_data import get_preview_card
from nonebot_plugin_aawarframe.rendering.renderer import CardRenderer


@pytest.mark.parametrize("theme", ["lacuna", "relay", "slice"])
def test_circuit_and_calendar_render_art_for_each_named_reward(theme):
    # An offline template fixture, not a network/image-decoding test.
    uri = "data:image/webp;base64,QUJD"
    card = Card(
        title="轮换",
        source="test",
        weekly_mode=True,
        artwork={"Nidus": uri, "野猪": uri, "紫晶执刑官源力石": uri},
        sections=[
            Section(
                title="普通回廊 · 战甲三选一",
                columns=["周期", "可选奖励"],
                rows=[["本周", "Nidus / 未知奖励 / 野猪"]],
            ),
            Section(
                title="12 月",
                columns=["日期", "类型", "任务 / 可选奖励"],
                rows=[
                    ["12-08", "任务", "击杀 100 名科腐者"],
                    ["12-09", "任务", "任务说明暂缺：UnmappedInternalTaskId"],
                    ["12-08", "奖励 · 二选一", "紫晶执刑官源力石\n新奖励"],
                ],
            ),
        ],
    )
    html = CardRenderer().html(card, theme=theme)
    assert html.count('class="item-art"') == 3
    assert "普通回廊" not in html and "二选一" in html and html.count("12-08") == 1
    assert "未知奖励" in html and "新奖励" in html
    assert "任务说明暂缺" in html and "UnmappedInternalTaskId" not in html


def test_subscription_index_keeps_id_without_three_repeated_column_headers():
    card = Card(
        title="我的订阅",
        source="AAWarframe · 订阅清单",
        sections=[
            Section(
                title="当前订阅 · 2 项",
                columns=["订阅"] * 3,
                rows=[["#1 中纪生存", "#23 满级 强力切割", ""]],
            )
        ],
    )
    html = CardRenderer().html(card)
    assert "#1</b>" in html and "#23</b>" in html and "满级 强力切割" in html
    assert "2 项" in html and "<th" not in html


def test_nightwave_groups_common_score_and_retains_an_exceptional_deadline():
    card = get_preview_card("nightwave")
    card.sections[0].rows = [
        ["制造者之触", "第一项任务目标", "1,000", "2 天", "今日新增"],
        ["夜灵猎人", "第二项任务目标", "1,000", "3 天", ""],
    ]
    html = CardRenderer().html(card)
    assert html.count("1,000") == 1 and "剩余 2 天" in html and "剩余 3 天" in html
    assert "今日新增" in html and "第一项任务目标" in html and "第二项任务目标" in html


def test_alert_removes_boilerplate_but_preserves_escaped_long_location():
    card = get_preview_card("subscription_fissure")
    card.subscription_notice.detail = (
        "中纪 · 塞德娜 <Hydron> / 任意非常长的地点 · 防御 · 02:00 结束"
    )
    html = CardRenderer().html(card)
    assert "匹配的裂缝任务" not in html
    assert "塞德娜 &lt;Hydron&gt; / 任意非常长的地点" in html
    assert "中纪" in html and "防御" in html and "02:00 结束" in html


def test_research_orders_missions_and_does_not_repeat_personal_tags():
    card = get_preview_card("archimedea")
    card.sections = [
        Section(title="2. 防御 · 低语者", rows=[["精英风险", "肃清", "具体限制"]]),
        Section(title="个人变量", rows=[["个人", "能量耗竭", "具体限制"]]),
    ]
    html = CardRenderer().html(card)
    assert "02</b>" in html and ">低语者</small>" in html
    assert html.count(">个人<") == 0 and "能量耗竭" in html
    assert 'class="claude-chip research-elite">精英风险' in html
