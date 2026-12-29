from types import SimpleNamespace

import httpx
import pytest

from nonebot_plugin_aawarframe.admin.server import create_app
from nonebot_plugin_aawarframe.config import RuntimeConfig
from nonebot_plugin_aawarframe.rendering.renderer import CardRenderer


class SettingsRegistry:
    def __init__(self):
        self.values = {}

    def read_setting(self, key, default):
        value = self.values.get(key)
        return (value[0], value[1]) if value else (default, 0)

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
        self.renderer = CardRenderer()

    def apply_runtime_config(self):
        self.applied += 1
        self.renderer.theme = self.config.aawarframe_render_theme


@pytest.fixture
def client():
    runtime = Runtime()
    app = create_app(runtime)
    transport = httpx.ASGITransport(app=app)
    return runtime, httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1")


async def test_card_preview_renders_known_features_and_rejects_unknown_ones(client):
    _, http = client
    async with http:
        preview = await http.get("/api/config/render-preview", params={"feature": "market"})
        assert preview.status_code == 200
        assert "market-page" in preview.text
        assert "sandbox" in preview.headers["content-security-policy"]
        assert preview.headers["x-frame-options"] == "SAMEORIGIN"
        unknown = await http.get("/api/config/render-preview", params={"feature": "../shared"})
        assert unknown.status_code == 404


async def test_runtime_config_api_exposes_safe_migration_report(client):
    runtime, http = client
    runtime.grq.values["config_migration_report"] = (
        {
            "status": "migrated",
            "summary": "配置格式已自动升级。",
            "backup_key": "app_config_legacy_s0_n0",
            "warnings": ["旧代理未自动启用。"],
            "preserved_fields": ["aawarframe_http_timeout"],
            "defaulted_fields": ["aawarframe_network_proxy"],
            "normalized_fields": ["aawarframe_worldstate_ttl"],
            "ignored_fields": ["aawarframe_worldstate_proxy"],
        },
        1,
    )
    async with http:
        response = await http.get("/api/config")
        assert response.status_code == 200
        report = response.json()["migration_report"]
        assert report["backup_key"] == "app_config_legacy_s0_n0"
        assert report["status"] == "migrated"
        assert report["preserved_fields"] == ["aawarframe_http_timeout"]
        assert "worldstate_proxy" in response.text
        assert "alice" not in response.text
        assert "secret" not in response.text


async def test_runtime_config_api_persists_and_applies(client):
    runtime, http = client
    async with http:
        initial = await http.get("/api/config")
        assert initial.status_code == 200
        assert initial.json()["values"]["http_timeout"] == 30
        assert initial.json()["values"]["worldstate_ttl"] == 300
        assert initial.json()["values"]["market_ttl"] == 60
        assert initial.json()["revision"] == 0
        assert initial.json()["values"]["network_proxy_configured"] is False
        assert "network_proxy" not in initial.json()["values"]
        assert "wiki_password" not in initial.text and "wiki_username" not in initial.text

        saved = await http.put(
            "/api/config",
            json={
                "revision": initial.json()["revision"],
                "http_timeout": 24,
                "network_proxy": "",
                "riven_passive": True,
                "riven_passive_threshold": 0.8,
            },
        )
        assert saved.status_code == 200
        assert saved.json()["restart_required"] == []
        assert runtime.config.aawarframe_http_timeout == 24
        assert runtime.config.aawarframe_network_proxy is None
        assert runtime.config.aawarframe_riven_passive is True
        assert runtime.applied == 1
        assert runtime.config_revision == 1
        assert runtime.grq.values["app_config"][0]["aawarframe_http_timeout"] == 24

        restored = await http.get("/api/config")
        assert restored.json()["values"]["riven_passive_threshold"] == 0.8


async def test_runtime_config_api_marks_restart_required(client):
    runtime, http = client
    async with http:
        response = await http.put(
            "/api/config",
            json={
                "revision": 0,
                "network_proxy": "http://proxy.example:8080",
                "render_concurrency": 1,
            },
        )
        assert response.status_code == 200
        assert set(response.json()["restart_required"]) == {"network_proxy", "render_concurrency"}


async def test_runtime_config_api_rejects_unknown_fields(client):
    _, http = client
    async with http:
        response = await http.put("/api/config", json={"unknown": True})
        assert response.status_code == 422


async def test_webui_api_is_accessible_without_password():
    runtime = Runtime()
    app = create_app(runtime)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1"
    ) as client:
        page = await client.get("/")
        config = await client.get("/api/config")
        assert page.status_code == 200
        assert "管理口令" not in page.text
        assert config.status_code == 200
        assert "admin_port" not in config.json()["values"]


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
    app = create_app(runtime)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1"
    ) as client:
        listed = await client.get("/api/groups")
        assert listed.status_code == 200
        item = listed.json()["items"][0]
        assert item["bot_id"] == "bot-1"
        assert item["group_id"] == "qq-group:group-1"
        assert item["enabled"] is True
        # Group metadata is optional when no connected adapter is available.
        assert item["name"] == ""
        assert item["number"] is None
        assert item["avatar"] is None

        saved = await client.put(
            "/api/groups",
            json={
                "bot_id": "bot-1",
                "group_id": "qq-group:group-1",
                "enabled": False,
            },
        )
        assert saved.status_code == 200
        assert runtime.control.groups["bot-1/qq-group:group-1"] is False

        unknown = await client.put(
            "/api/groups",
            json={
                "bot_id": "bot-1",
                "group_id": "qq-group:unknown",
                "enabled": True,
            },
        )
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
        transport=httpx.ASGITransport(app=create_app(SimpleNamespace(grq=SimpleNamespace()))),
        base_url="http://127.0.0.1",
    )
    monkeypatch.setattr(httpx, "AsyncClient", FakeGithubClient)
    async with real_client as client:
        first = await client.get("/api/updates")
        second = await client.get("/api/updates")
        assert first.status_code == second.status_code == 200
        assert first.json()["latest_version"] == "v999.0.0"
        assert first.json()["update_available"] is True
        assert first.json()["release_notes"] == "Release notes"
        assert FakeGithubClient.calls == 1


async def test_webui_rejects_dns_rebinding_and_cross_origin_requests():
    app = create_app(Runtime())
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1"
    ) as client:
        rebound = await client.get("/api/config", headers={"Host": "attacker.example"})
        assert rebound.status_code == 400

        cross_origin = await client.put(
            "/api/config",
            headers={"Origin": "https://attacker.example"},
            json={"revision": 0, "http_timeout": 20},
        )
        assert cross_origin.status_code == 403


async def test_runtime_config_api_rejects_stale_revisions(client):
    runtime, http = client
    async with http:
        first = await http.put("/api/config", json={"revision": 0, "http_timeout": 25})
        stale = await http.put("/api/config", json={"revision": 0, "http_timeout": 40})

        assert first.status_code == 200
        assert first.json()["revision"] == 1
        assert stale.status_code == 409
        assert runtime.config.aawarframe_http_timeout == 25
        assert runtime.config_revision == 1


async def test_runtime_config_api_never_returns_proxy_credentials_or_path(client):
    runtime, http = client
    runtime.config = RuntimeConfig(
        aawarframe_network_proxy="http://alice:secret@proxy.example:8080/path?token=private"
    )
    async with http:
        response = await http.get("/api/config")
        body = response.text
        values = response.json()["values"]

        assert values["network_proxy_configured"] is True
        assert values["network_proxy_display"] == "http://proxy.example:8080"
        for secret in ("alice", "secret", "private", "/path"):
            assert secret not in body


async def test_omitting_proxy_from_config_update_preserves_existing_secret(client):
    runtime, http = client
    proxy = "http://alice:secret@proxy.example:8080"
    runtime.config = RuntimeConfig(aawarframe_network_proxy=proxy)
    async with http:
        response = await http.put("/api/config", json={"revision": 0, "http_timeout": 22})

        assert response.status_code == 200
        assert str(runtime.config.aawarframe_network_proxy).startswith(proxy)


async def test_config_reset_restores_one_group_without_touching_other_groups(client):
    runtime, http = client
    runtime.config = RuntimeConfig(
        aawarframe_http_timeout=20,
        aawarframe_network_proxy="http://proxy.example:8080",
        aawarframe_render_concurrency=1,
        aawarframe_riven_passive=True,
        aawarframe_riven_passive_threshold=0.91,
        aawarframe_riven_passive_cooldown=120,
    )
    async with http:
        reset = await http.post("/api/config/reset", json={"revision": 0, "group": "riven"})

        assert reset.status_code == 200
        assert reset.json()["restart_required"] == []
        assert runtime.config.aawarframe_riven_passive is False
        assert runtime.config.aawarframe_riven_passive_threshold == 0.72
        assert runtime.config.aawarframe_riven_passive_cooldown == 60
        assert runtime.config.aawarframe_http_timeout == 20
        assert str(runtime.config.aawarframe_network_proxy).startswith("http://proxy.example:8080")

        reset_network = await http.post(
            "/api/config/reset",
            json={"revision": reset.json()["revision"], "group": "network"},
        )
        assert reset_network.status_code == 200
        assert set(reset_network.json()["restart_required"]) == {"network_proxy"}
        assert runtime.config.aawarframe_http_timeout == 30
        assert runtime.config.aawarframe_network_proxy is None


async def test_theme_preview_save_and_reset_are_independent(client):
    runtime, http = client
    async with http:
        initial = (await http.get("/api/config")).json()
        assert initial["values"]["render_theme"] == "lacuna"
        assert initial["values"]["qq_native_keyboard"] is False
        result = await http.get("/api/config/render-preview", params={"theme": "relay"})
        assert result.status_code == 200
        assert runtime.renderer.theme == "lacuna"
        invalid = await http.get("/api/config/render-preview", params={"theme": "../private"})
        assert invalid.status_code == 422
        saved = await http.put(
            "/api/config",
            json={
                "revision": 0,
                "render_theme": "slice",
                "qq_native_keyboard": True,
            },
        )
        assert saved.status_code == 200
        assert saved.json()["restart_required"] == []
        assert runtime.renderer.theme == "slice"
        assert runtime.grq.values["app_config"][0]["aawarframe_render_theme"] == "slice"
        assert runtime.grq.values["app_config"][0]["aawarframe_qq_native_keyboard"] is True
        invalid = await http.put("/api/config", json={"revision": 1, "render_theme": "unknown"})
        assert invalid.status_code == 422
        reset = await http.post("/api/config/reset", json={"revision": 1, "group": "render"})
        assert reset.status_code == 200
        assert runtime.renderer.theme == "lacuna"
        assert runtime.config.aawarframe_qq_native_keyboard is True
        reset = await http.post("/api/config/reset", json={"revision": 2, "group": "qq"})
        assert reset.status_code == 200
        assert runtime.config.aawarframe_qq_native_keyboard is False
