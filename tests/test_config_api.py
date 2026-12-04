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
        assert token_file.read_text().rstrip("\r\n") == "replacement-password-456"

        old_session = await client.get("/api/session")
        assert old_session.status_code == 401
        client.headers["Authorization"] = "Bearer replacement-password-456"
        new_session = await client.get("/api/session")
        assert new_session.status_code == 200


async def test_qq_group_switch_api_persists_only_known_groups():
    class GroupControl:
        def __init__(self):
            self.groups = {"bot-1/qq-group:group-1": True}

        def set_group(self, bot_id, group_id, enabled):
            self.groups[f"{bot_id}/{group_id}"] = enabled

    runtime = SimpleNamespace(
        grq=SimpleNamespace(),
        control=GroupControl(),
    )
    app = create_app(runtime, "long-test-password-12345")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://test"
    ) as client:
        client.headers["Authorization"] = "Bearer long-test-password-12345"
        listed = await client.get("/api/groups")
        assert listed.status_code == 200
        assert listed.json()["items"] == [{
            "bot_id": "bot-1", "group_id": "qq-group:group-1", "enabled": True,
        }]

        saved = await client.put("/api/groups", json={
            "bot_id": "bot-1", "group_id": "qq-group:group-1", "enabled": False,
        })
        assert saved.status_code == 200
        assert runtime.control.groups["bot-1/qq-group:group-1"] is False

        unknown = await client.put("/api/groups", json={
            "bot_id": "bot-1", "group_id": "qq-group:unknown", "enabled": True,
        })
        assert unknown.status_code == 404


async def test_latest_release_api_compares_versions_and_caches(monkeypatch):
    class FakeResponse:
        status_code = 200

        def raise_for_status(self):
            return None

        def json(self):
            return {
                "tag_name": "v999.0.0",
                "html_url": "https://github.com/nekox41/nonebot-plugin-aawarframe/releases/tag/v999.0.0",
                "published_at": "2026-12-04T00:00:00Z",
                "body": "Release notes",
            }

    class FakeGithubClient:
        calls = 0

        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def get(self, url):
            type(self).calls += 1
            return FakeResponse()

    real_client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(
            SimpleNamespace(grq=SimpleNamespace()), "long-test-password-12345"
        )),
        base_url="https://test",
    )
    monkeypatch.setattr(httpx, "AsyncClient", FakeGithubClient)
    async with real_client as client:
        client.headers["Authorization"] = "Bearer long-test-password-12345"
        first = await client.get("/api/updates")
        second = await client.get("/api/updates")
        assert first.status_code == second.status_code == 200
        assert first.json()["latest_version"] == "v999.0.0"
        assert first.json()["update_available"] is True
        assert first.json()["release_notes"] == "Release notes"
        assert FakeGithubClient.calls == 1
