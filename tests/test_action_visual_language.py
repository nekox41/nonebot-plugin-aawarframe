"""Regression tests for the action cards as delivered by CardRenderer."""

from html.parser import HTMLParser

import pytest

from nonebot_plugin_aawarframe.rendering.preview_data import get_preview_card
from nonebot_plugin_aawarframe.rendering.renderer import CardRenderer


class Visible(HTMLParser):
    def __init__(self, markup):
        super().__init__()
        self.hidden = False
        self.content = []
        self.feed(markup)

    def handle_starttag(self, tag, attrs):
        if tag in {"style", "title"}:
            self.hidden = True

    def handle_endtag(self, tag):
        if tag in {"style", "title"}:
            self.hidden = False

    def handle_data(self, value):
        if not self.hidden and value.strip():
            self.content.append(value.strip())


@pytest.mark.parametrize("theme", ["lacuna", "relay", "slice"])
def test_stage_chances_do_not_disguise_an_absent_drop_as_zero(theme):
    card = get_preview_card("bounties")
    reward = card.bounty_items[0].rewards[0]
    reward.name = "特别长的部件名称 <未确认>"
    reward.chances = [None, 0, 0.125, 1]
    markup = CardRenderer(theme=theme).html(card)
    text = Visible(markup).content
    assert "特别长的部件名称 <未确认>" in text and "<未确认>" not in markup
    assert all(x in text for x in ("—", "0.00%", "12.50%", "100.00%"))
    assert "--chance:12.5%" in markup and 'class="item-art"' not in markup


def test_fissure_filter_badges_escape_values_and_keep_individual_tickets():
    card = get_preview_card("steel_fissures")
    card.fissure_filters = ["中纪", "拦截<测试>"]
    markup = CardRenderer().html(card)
    assert 'class="fs-notice">筛选：' in markup
    assert 'class="fs-row"' in markup and 'class="fs-pod"' in markup
    assert "拦截&lt;测试&gt;" in markup
    assert "筛选：中纪 / 拦截<测试>" in Visible(markup).content
    assert "7m" in Visible(markup).content and "fs-timer-text--urgent" in markup


def test_cycles_keep_transition_timing_without_repeating_section_title():
    card = get_preview_card("cycles")
    item = card.cycle_items[0]
    card.cycle_items = [item]
    card.title = item.name
    markup = CardRenderer().html(card)
    text = Visible(markup).content
    assert text.count(item.name) == 1
    assert f"→ {item.next_state}" in text and item.remaining_short in text
    assert "当前状态" not in text and "下一状态" not in text


def test_hunt_route_separates_planet_and_keeps_only_actual_modifiers():
    card = get_preview_card("archon")
    markup = CardRenderer().html(card)
    board = card.operation_board
    assert board.reward in Visible(markup).content
    assert markup.count('class="operation-planet"') == sum(bool(t.planet) for t in board.tasks)
    assert 'class="operation-task__field operation-task__field--modifier"' in markup
    assert not any(x in Visible(markup).content for x in ("任务类型", "地点", "修饰条件"))


def test_infestation_keeps_the_real_defender_reward():
    card = get_preview_card("invasions")
    inv = card.operation_board.invasions[0]
    inv.infestation = True
    inv.attacker_rewards = []
    inv.defender_rewards = ["电磁力场装置 ×3"]
    card.operation_board.invasions = [inv]
    text = Visible(CardRenderer().html(card)).content
    assert "电磁力场装置 ×3" in text and "无防守方奖励" not in text
    assert any(t.startswith("清除 ") for t in text)


def test_one_stage_uses_reward_tiles_not_a_sparse_matrix():
    card = get_preview_card("challenge_bounties")
    job = card.bounty_items[0]
    job.reward_labels = ["完成奖励"]
    job.rewards[0].chances = [0.0625]
    markup = CardRenderer().html(card)
    assert (
        'class="drop-case__grid"' in markup and 'class="claude-table bounty-rewards"' not in markup
    )
    assert "6.25%" in Visible(markup).content and "完成奖励" in Visible(markup).content
