"""Standalone Playwright browser installer.

This module deliberately lives outside the NoneBot plugin package so invoking
its console script does not execute nonebot_plugin_aawarframe.__init__.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path


def browser_path() -> Path:
    """Return the shared browser directory used by all AaWarframe installations."""
    configured = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    if configured:
        return Path(configured).expanduser()

    configured = os.environ.get("AAWARFRAME_PLAYWRIGHT_BROWSERS_PATH")
    if configured:
        return Path(configured).expanduser()

    return Path.home() / ".cache" / "aawarframe" / "playwright"


def configure_browser_path() -> Path:
    """Set Playwright's browser path before htmlrender initializes Playwright."""
    path = browser_path().resolve()
    os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(path))
    return Path(os.environ["PLAYWRIGHT_BROWSERS_PATH"]).expanduser()


def main() -> int:
    """Install Chromium into the shared cache for the active Python environment."""
    parser = argparse.ArgumentParser(
        description="Install the Playwright Chromium browser used by Aa's Warframe plugin."
    )
    parser.add_argument(
        "--with-deps",
        action="store_true",
        help="also install Linux system dependencies (may require root privileges)",
    )
    args = parser.parse_args()

    path = configure_browser_path()
    path.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()

    if args.with_deps:
        deps = subprocess.run(
            [sys.executable, "-m", "playwright", "install-deps", "chromium"],
            env=env,
            check=False,
        )
        if deps.returncode:
            return deps.returncode

    print(f"Playwright browser directory: {path}", flush=True)
    print("Installing/verifying Chromium...", flush=True)
    result = subprocess.run(
        [sys.executable, "-m", "playwright", "install", "chromium"],
        env=env,
        check=False,
    )
    if result.returncode == 0:
        print("Chromium is ready. Other NoneBot projects using this account can share it.")
    return result.returncode


if __name__ == "__main__":
    raise SystemExit(main())
