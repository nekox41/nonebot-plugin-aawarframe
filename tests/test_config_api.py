"""Web management endpoints are removed; the independent Core API remains."""

import tomllib
from pathlib import Path

import httpx
import pytest

from nonebot_plugin_aawarframe import api


@pytest.mark.parametrize(
    "path",
    [
        "/",
        "/aawarframe/",
        "/app.js",
        "/style.css",
        "/api/session",
        "/api/config",
        "/api/config/reset",
        "/api/config/render-preview",
        "/api/overview",
        "/api/ocr/status",
        "/api/updates",
        "/api/groups",
        "/api/groups/batch",
        "/api/access",
        "/api/subscriptions",
        "/api/subscriptions/1",
        "/api/status",
    ],
)
async def test_web_management_routes_are_not_exposed(path):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=api.app), base_url="http://internal"
    ) as client:
        for method in ("GET", "POST", "PUT", "DELETE"):
            response = await client.request(method, path)
            assert response.status_code == 404


def test_only_core_routes_remain_and_packaging_has_no_webui_assets():
    paths = {route.path for route in api.app.routes}
    assert "/v1/query" in paths and "/v1/route" in paths
    assert "/v1/notifications/claim" in paths
    assert not any(path.startswith(("/api/", "/aawarframe")) for path in paths)
    root = Path(__file__).parents[1]
    assert not (root / "nonebot_plugin_aawarframe/admin").exists()
    config = tomllib.loads((root / "pyproject.toml").read_text())
    assert not any("nonebot2[fastapi]" in item for item in config["project"]["dependencies"])
    assert any(item.startswith("fastapi>=") for item in config["project"]["dependencies"])
    package_data = config["tool"]["setuptools"]["package-data"]["nonebot_plugin_aawarframe"]
    assert not any("admin" in item for item in package_data)
