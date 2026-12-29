import os
import subprocess
import sys
from pathlib import Path

from aawarframe_browser_cli import browser_path, configure_browser_path


def test_browser_cli_help_does_not_initialize_nonebot():
    script = Path(__file__).resolve().parents[1] / "aawarframe_browser_cli.py"
    result = subprocess.run(
        [sys.executable, str(script), "--help"],
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert "Install the Playwright Chromium browser" in result.stdout


def test_installed_entry_point_is_standalone():
    code = """
import importlib.metadata
import sys

entry, = importlib.metadata.entry_points(group="console_scripts", name="aawarframe-install-browser")
assert entry.value == "aawarframe_browser_cli:main"
main = entry.load()
assert "nonebot" not in sys.modules
assert "nonebot_plugin_aawarframe" not in sys.modules
sys.argv[:] = [entry.name, "--help"]
main()
"""
    result = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert "Install the Playwright Chromium browser" in result.stdout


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
