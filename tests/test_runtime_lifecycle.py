"""Removing WebUI must not require an HTTP server or break core lifecycle."""

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
from fastapi import FastAPI

from nonebot_plugin_aawarframe import bootstrap
from nonebot_plugin_aawarframe.infrastructure.riven_ocr import RivenOCR


async def test_startup_accepts_no_server_driver_and_shutdown_closes_runtime(monkeypatch):
    callbacks = {}

    class Driver:
        type = "httpx+websockets"

        @property
        def server_app(self):
            raise AssertionError("The plugin must not access or mount a server app")

        def on_startup(self, callback):
            callbacks["start"] = callback

        def on_shutdown(self, callback):
            callbacks["stop"] = callback

    runtime = SimpleNamespace(start=AsyncMock(), close=AsyncMock())
    monkeypatch.setattr(bootstrap, "get_driver", lambda: Driver())
    monkeypatch.setattr(bootstrap, "get_runtime", lambda: runtime)
    monkeypatch.setattr(bootstrap, "_runtime", runtime)
    bootstrap.setup()
    await callbacks["start"]()
    runtime.start.assert_awaited_once()
    await callbacks["stop"]()
    runtime.close.assert_awaited_once()
    assert bootstrap._runtime is None


async def test_no_webui_is_mounted_on_host_fastapi_app(monkeypatch):
    callbacks = {}
    app = FastAPI()
    driver = SimpleNamespace(
        type="fastapi+httpx+websockets",
        server_app=app,
        on_startup=lambda fn: callbacks.update(start=fn),
        on_shutdown=lambda fn: callbacks.update(stop=fn),
    )
    runtime = SimpleNamespace(start=AsyncMock())
    monkeypatch.setattr(bootstrap, "get_driver", lambda: driver)
    monkeypatch.setattr(bootstrap, "get_runtime", lambda: runtime)
    bootstrap.setup()
    await callbacks["start"]()
    assert not any(getattr(route, "path", "").startswith("/aawarframe") for route in app.routes)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://host"
    ) as client:
        assert (await client.get("/aawarframe/")).status_code == 404


def test_packaged_ocr_integrity_and_lazy_process_are_independent_of_management():
    root = Path(__file__).parents[1] / "nonebot_plugin_aawarframe/assets/ocr"
    manifest = json.loads((root / "manifest.json").read_text())
    assert manifest["version"] == 1
    assert {
        "det.onnx",
        "rec.onnx",
        "warframe_riven_dict.txt",
        "riven_template_32.json",
    } <= manifest["files"].keys()
    for name, digest in manifest["files"].items():
        assert hashlib.sha256((root / name).read_bytes()).hexdigest() == digest
    ocr = RivenOCR()
    assert ocr.process is None
