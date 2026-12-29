"""Structural checks for the WebUI shell."""

from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).parents[1] / "nonebot_plugin_aawarframe" / "admin" / "static"


class ShellParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.elements = {}
        self.duplicate_ids = set()
        self.navigation = {}

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if element_id := attrs.get("id"):
            if element_id in self.elements:
                self.duplicate_ids.add(element_id)
            self.elements[element_id] = (tag, attrs)
        if target := attrs.get("data-view"):
            self.navigation[target] = attrs


def parse_shell():
    parser = ShellParser()
    parser.feed((ROOT / "index.html").read_text(encoding="utf-8"))
    return parser


def test_navigation_links_resolve_to_unique_views():
    shell = parse_shell()
    assert not shell.duplicate_ids
    assert set(shell.navigation) == {"dashboard", "groups", "subscriptions", "settings"}
    for name, attrs in shell.navigation.items():
        assert attrs["href"] == f"#{name}"
        assert shell.elements[f"{name}-view"][0] == "section"
    assert shell.navigation["dashboard"]["aria-current"] == "page"


def test_preview_is_sandboxed_and_has_an_accessible_title():
    shell = parse_shell()
    tag, attrs = shell.elements["card-preview"]
    assert tag == "iframe"
    assert "sandbox" in attrs
    assert attrs["title"]
    assert attrs["src"].startswith("api/config/render-preview")
    assert shell.elements["main-content"][0] == "main"
    assert "cfg-render-template" not in shell.elements


def test_controls_have_real_form_and_status_elements():
    shell = parse_shell()
    for name in ("settings-form", "subscription-form"):
        assert shell.elements[name][0] == "form"
    assert shell.elements["status-message"][1]["role"] == "status"


def test_preview_theme_is_a_real_select():
    shell = parse_shell()
    assert shell.elements["preview-theme"][0] == "select"
    assert 'name="render_theme"' in (ROOT / "index.html").read_text(encoding="utf-8")
