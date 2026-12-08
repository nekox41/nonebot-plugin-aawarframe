"""Structural regression tests for the WebUI application shell."""

from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).parents[1] / "nonebot_plugin_aawarframe" / "admin" / "static"


class ShellParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids = set()
        self.duplicate_ids = set()
        self.views = set()
        self.targets = []
        self.nav_items = []
        self.elements = {}

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        element_id = attrs.get("id")
        if element_id:
            if element_id in self.ids:
                self.duplicate_ids.add(element_id)
            self.ids.add(element_id)
            self.elements[element_id] = (tag, attrs)
            if element_id.endswith("-view"):
                self.views.add(element_id.removesuffix("-view"))
        target = attrs.get("data-view")
        if target:
            self.targets.append(target)
            if "nav-item" in attrs.get("class", "").split():
                self.nav_items.append((target, attrs))


def parse_shell():
    parser = ShellParser()
    parser.feed((ROOT / "index.html").read_text(encoding="utf-8"))
    return parser


def test_every_navigation_target_has_a_real_page_and_no_duplicate_ids():
    parser = parse_shell()

    assert parser.duplicate_ids == set()
    assert parser.targets
    assert set(parser.targets) <= parser.views
    assert {target for target, _ in parser.nav_items} == parser.views


def test_shell_has_accessible_main_navigation_and_theme_control():
    parser = parse_shell()

    assert parser.elements["main-content"][0] == "main"
    assert parser.elements["main-content"][1].get("tabindex") == "-1"
    theme_tag, theme_attrs = parser.elements["theme-toggle"]
    assert theme_tag == "button"
    assert theme_attrs.get("type") == "button"
    assert theme_attrs.get("aria-label")
    assert theme_attrs.get("aria-pressed") == "false"
    assert any(attrs.get("aria-current") == "page" for _, attrs in parser.nav_items)
    assert "subscription-matrix" in parser.ids


def test_theme_toggle_is_persisted_without_making_storage_mandatory():
    script = (ROOT / "app.js").read_text(encoding="utf-8")

    assert "aawarframe-webui-theme" in script
    assert "localStorage.getItem" in script
    assert "localStorage.setItem" in script
    assert "catch(_)" in script
    assert "aria-pressed" in script


def test_design_system_has_light_dark_themes_and_accessible_responsive_rules():
    stylesheet = (ROOT / "style.css").read_text(encoding="utf-8")

    assert "--canvas:#f4f6fa" in stylesheet
    assert ':root[data-theme="dark"]' in stylesheet
    assert "@media(max-width:720px)" in stylesheet
    assert "@media(prefers-reduced-motion:reduce)" in stylesheet
    assert ":focus-visible" in stylesheet

def test_subscription_row_group_name_is_resolved_in_each_render_scope():
    script = (ROOT / "app.js").read_text(encoding="utf-8")

    assert "function subscriptionGroupName(item)" in script
    assert script.count("const groupName=subscriptionGroupName(item)") == 2

def test_settings_ui_uses_revision_safe_secret_aware_proxy_and_reset_controls():
    script = (ROOT / "app.js").read_text(encoding="utf-8")
    markup = (ROOT / "index.html").read_text(encoding="utf-8")

    assert "configRevision" in script
    assert "network_proxy_configured" in script
    assert "cfg-network-proxy-clear" in script
    assert "config/reset" in script
    assert 'id="settings-search"' in markup
    assert 'id="reset-all-settings"' in markup
    assert 'data-reset-group="network"' in markup

def test_config_migration_notice_is_exposed_without_legacy_secret_values():
    script = (ROOT / "app.js").read_text(encoding="utf-8")
    markup = (ROOT / "index.html").read_text(encoding="utf-8")

    assert "migration_report" in script
    assert "config-migration-message" in script
    assert 'id="config-migration-notice"' in markup
    assert 'id="config-migration-backup"' in markup
    assert 'id="config-migration-fields"' in markup
    assert "report.preserved_fields" in script

