from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from nonebot_plugin_aawarframe.admin.server import create_app
from nonebot_plugin_aawarframe.config import RuntimeConfig


class SettingsRegistry:
    def __init__(self):
        self.values = {}

    def write_setting(self, key, value, revision):
        current = self.values.get(key, (None, 0))[1]
        if current != revision:
            raise ValueError("配置已修改，请刷新后重试")
        self.values[key] = (value, revision + 1)
        return revision + 1


class Runtime:
    def __init__(self):
        self.grq = SettingsRegistry()
        self.config = RuntimeConfig()
        self.config_revision = 0
        self.applied = 0

    def apply_runtime_config(self):
        self.applied += 1


@pytest.fixture
def client():
    runtime = Runtime()
    app = create_app(runtime, "long-test-password-12345")
    transport = httpx.ASGITransport(app=app)
    return runtime, httpx.AsyncClient(transport=transport, base_url="https://test")


async def test_runtime_config_api_persists_and_applies(client):
    runtime, http = client
    async with http:
        http.headers["Authorization"] = "Bearer long-test-password-12345"
        initial = await http.get("/api/config")
        assert initial.status_code == 200
        assert initial.json()["values"]["http_timeout"] == 12

        saved = await http.put("/api/config", json={
            "http_timeout": 24,
            "worldstate_proxy": "",
            "riven_passive": True,
            "riven_passive_threshold": 0.8,
        })
        assert saved.status_code == 200
        assert saved.json()["restart_required"] == []
        assert runtime.config.aawarframe_http_timeout == 24
        assert runtime.config.aawarframe_worldstate_proxy is None
        assert runtime.config.aawarframe_riven_passive is True
        assert runtime.applied == 1
        assert runtime.config_revision == 1
        assert runtime.grq.values["app_config"][0]["aawarframe_http_timeout"] == 24

        restored = await http.get("/api/config")
        assert restored.json()["values"]["riven_passive_threshold"] == 0.8


async def test_runtime_config_api_marks_restart_required(client):
    runtime, http = client
    async with http:
        http.headers["Authorization"] = "Bearer long-test-password-12345"
        response = await http.put("/api/config", json={
            "worldstate_proxy": "http://proxy.example:8080",
            "admin_port": 9443,
        })
        assert response.status_code == 200
        assert set(response.json()["restart_required"]) == {"worldstate_proxy", "admin_port"}


async def test_runtime_config_api_rejects_unknown_fields(client):
    _, http = client
    async with http:
        http.headers["Authorization"] = "Bearer long-test-password-12345"
        response = await http.put("/api/config", json={"unknown": True})
        assert response.status_code == 422


from pathlib import Path
from types import SimpleNamespace

import httpx


async def test_admin_password_can_be_rotated_and_is_persisted(tmp_path):
    token_file = tmp_path / "admin" / "password"
    app = create_app(
        SimpleNamespace(grq=SimpleNamespace()),
        "initial-admin-password-123",
        token_file=token_file,
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://test"
    ) as client:
        client.headers["Authorization"] = "Bearer initial-admin-password-123"
        changed = await client.put(
            "/api/admin/password", json={"password": "replacement-password-456"}
        )
        assert changed.status_code == 200
        assert token_file.read_text().rstrip("\\r\\n") == "replacement-password-456"

        old_session = await client.get("/api/session")
        assert old_session.status_code == 401
        client.headers["Authorization"] = "Bearer replacement-password-456"
        new_session = await client.get("/api/session")
        assert new_session.status_code == 200
