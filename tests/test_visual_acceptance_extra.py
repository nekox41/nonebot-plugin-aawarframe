"""Whole-template contract and scope assertions independent of Chromium/network."""

from datetime import UTC, datetime, timedelta
from html.parser import HTMLParser
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from nonebot_plugin_aawarframe.localization import resolver
from nonebot_plugin_aawarframe.models.common import Card, Section, Snapshot
from nonebot_plugin_aawarframe.rendering.preview_data import PREVIEW_CARDS, get_preview_card
from nonebot_plugin_aawarframe.rendering.renderer import THEMES, CardRenderer
from nonebot_plugin_aawarframe.services.fissures import build_fissures
from nonebot_plugin_aawarframe.services.public_weeklies import classify, feature_key
from nonebot_plugin_aawarframe.services.weekly import week_bounds


class ImageDocument(HTMLParser):
    """Inspect visible body text and actual elements, not CSS selectors."""

    def __init__(self):
        super().__init__()
        self.in_body = False
        self.tags = []
        self.text = []
        self.images = []

    def handle_starttag(self, tag, attrs):
        if tag == "body":
            self.in_body = True
        if self.in_body:
            self.tags.append(tag)
            if tag == "img":
                self.images.append(dict(attrs))

    def handle_endtag(self, tag):
        if tag == "body":
            self.in_body = False

    def handle_data(self, data):
        if self.in_body:
            self.text.append(data)

    @property
    def content(self):
        return "".join(self.text)


@pytest.mark.parametrize("theme", sorted(THEMES))
def test_every_template_renders_three_themes_once_per_status_without_fake_ui(theme):
    renderer = CardRenderer()
    paths = renderer.environment.list_templates()
    installed = {p.split("/")[0] for p in paths if p.endswith("/claude.html")}
    assert installed == {*PREVIEW_CARDS, "steel_fissures", "railjack_fissures"}
    for name in sorted(installed):
        card = get_preview_card(name)
        assert renderer._template_name(card) == f"{name}/claude.html"
        for stale in (False, True):
            card.stale = stale
            document = ImageDocument()
            document.feed(renderer.html(card, theme=theme))
            assert document.content.count("显示上次记录") == int(stale), (
                name,
                theme,
                document.content[:200],
            )
            assert document.tags.count("h1") == 1, (name, theme)
            assert not {"button", "a", "form", "input", "select", "iframe"} & set(document.tags), (
                name,
                theme,
            )
            assert "非已成交价格" not in document.content and "By. Aameow" not in document.content
            assert all(image.get("src", "").startswith("data:image/") for image in document.images)


def test_untranslated_live_tau_ids_are_distinct_unknown_nodes_not_fake_names(monkeypatch):
    known = SimpleNamespace(
        name=lambda: "真实译名",
        metadata={"systemName": "火星", "missionName": "防御"},
    )
    grq = SimpleNamespace(
        get=lambda domain, key: known if domain == "Node" and key == "SolNode1" else None,
        translate=Mock(side_effect=lambda domain, key: key),
    )
    monkeypatch.setattr(resolver, "get_grq", lambda: grq)
    monkeypatch.setattr("nonebot_plugin_aawarframe.services.fissures.translate", str)
    now = datetime(2026, 12, 29, tzinfo=UTC)
    snapshot = Snapshot(
        source="recorded",
        fetched_at=now,
        data={
            "ActiveMissions": [
                {
                    "Node": key,
                    "Modifier": "VoidT6",
                    "Hard": False,
                    "Activation": now.isoformat(),
                    "Expiry": (now + timedelta(minutes=30)).isoformat(),
                }
                for key in ("TauNode99991", "TauNode99992", "SolNode1")
            ]
        },
    )
    card = build_fissures(snapshot, now)
    assert card.item_total == 3
    assert len({item.node for item in card.fissure_items}) == 3
    assert "真实译名" in {item.node for item in card.fissure_items}
    assert resolver.node_info("SolNode1")["systemName"] == "火星"
    html = CardRenderer().html(card)
    assert "TauNode99991" not in html and "TauNode99992" not in html
    assert "Tau 99991" in html and "Tau 99992" in html
    assert "未知任务" in html and "未知星球" in html
    assert "真实译名" in html
    grq.translate.assert_any_call("Node", "TauNode99991")


def test_private_subscription_fields_cannot_enter_public_weekly_cache():
    now = datetime(2026, 12, 29, tzinfo=UTC)
    _, end = week_bounds(now)
    for feature in [key for key in PREVIEW_CARDS if key.startswith("subscription_")]:
        card = get_preview_card(feature)
        # A mixed flags/card regression must not make account events public.
        card.weekly_report = True
        card.fetched_at = now
        card.rotation_expiry = card.render_cache_until = end
        assert feature_key(card) is None
        assert classify(card, now) is None
    mine = Card(
        title="我的订阅",
        source="AAWarframe · 订阅清单",
        fetched_at=now,
        sections=[Section(title="当前订阅 · 1 项", rows=[["#1 武器交易提醒"]])],
        rotation_expiry=end,
        render_cache_until=end,
        weekly_mode=True,
    )
    assert feature_key(mine) is None and classify(mine, now) is None


def test_fissure_css_contract_and_three_theme_token_coverage():
    import re

    renderer = CardRenderer()
    css, _, _ = renderer.environment.loader.get_source(
        renderer.environment, "shared/features/fissures-claude.css"
    )
    template, _, _ = renderer.environment.loader.get_source(
        renderer.environment, "shared/fissures_claude.html"
    )
    required = set(re.findall(r"\bfs-[a-z0-9-]+", template))
    required.discard("fs-tier--")
    required.discard("fs-timer-text--")
    required.discard("fs-bar-fill--")
    required.discard("fs-faction-dot--")
    required.discard("fs-panel--")
    required.discard("fs-counter-pill--")
    required.discard("fs-card--")
    assert all("." + cls in css for cls in required), required
    theme_tokens = []
    for theme in THEMES:
        match = re.search(r':root\[data-theme="' + theme + r'"\]\s*\{([^}]+)\}', css)
        assert match is not None
        theme_tokens.append(set(re.findall(r"--fs-[a-z-]+(?=:)", match[1])))
    assert len(theme_tokens[0]) == 18 and all(tokens == theme_tokens[0] for tokens in theme_tokens)
    for tier in ("lith", "meso", "neo", "axi", "requiem", "omnia"):
        assert ".fs-tier--" + tier in css
    for faction in (
        "grineer",
        "corpus",
        "infested",
        "corrupted",
        "murmur",
        "sentient",
        "tau",
        "default",
    ):
        assert ".fs-faction-dot--" + faction in css
    for urgency in ("normal", "warn", "urgent"):
        assert ".fs-bar-fill--" + urgency in css and ".fs-timer-text--" + urgency in css
    for mode in ("normal", "steel", "railjack"):
        assert ".fs-panel--" + mode in css and ".fs-counter-pill--" + mode in css
    for feature, width in (
        ("fissures", 1120),
        ("normal_fissures", 720),
        ("steel_fissures", 720),
        ("railjack_fissures", 720),
    ):
        card = get_preview_card(feature)
        assert renderer.render_width(card) == width
        assert "fissures_vm" in card.model_dump()
    assert renderer.render_width(get_preview_card("subscription_fissure")) == 1200
    assert renderer.render_width(get_preview_card("weekly_report")) == 1800
