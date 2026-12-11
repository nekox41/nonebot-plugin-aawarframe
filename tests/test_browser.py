import os
from pathlib import Path

from nonebot_plugin_aawarframe.browser import browser_path, configure_browser_path


def test_browser_path_uses_shared_home_directory(monkeypatch, tmp_path: Path):
    monkeypatch.delenv("PLAYWRIGHT_BROWSERS_PATH", raising=False)
    monkeypatch.delenv("AAWARFRAME_PLAYWRIGHT_BROWSERS_PATH", raising=False)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)

    assert browser_path() == tmp_path / ".cache" / "aawarframe" / "playwright"


def test_configure_browser_path_supports_custom_directory(monkeypatch, tmp_path: Path):
    custom = tmp_path / "shared-browsers"
    monkeypatch.delenv("PLAYWRIGHT_BROWSERS_PATH", raising=False)
    monkeypatch.setenv("AAWARFRAME_PLAYWRIGHT_BROWSERS_PATH", str(custom))

    assert configure_browser_path() == custom
    assert os.environ["PLAYWRIGHT_BROWSERS_PATH"] == str(custom)


def test_playwright_environment_takes_precedence(monkeypatch, tmp_path: Path):
    configured = tmp_path / "playwright"
    custom = tmp_path / "aawarframe"
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(configured))
    monkeypatch.setenv("AAWARFRAME_PLAYWRIGHT_BROWSERS_PATH", str(custom))

    assert browser_path() == configured
