from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI

from nonebot_plugin_aawarframe.admin.server import WEBUI_MOUNT_PATH, register_webui


def make_runtime(tmp_path):
    return SimpleNamespace(
        grq=object(),
        config=SimpleNamespace(aawarframe_cache_dir=tmp_path),
    )


def make_driver():
    return SimpleNamespace(
        type="fastapi",
        server_app=FastAPI(),
        config=SimpleNamespace(host="127.0.0.1", port=8080),
    )


async def request(app, path, *, client=("127.0.0.1", 12345), headers=None):
    transport = httpx.ASGITransport(app=app, client=client)
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://127.0.0.1:8080",
        headers={"host": "127.0.0.1:8080", **(headers or {})},
    ) as session:
        return await session.get(path)


async def test_webui_is_mounted_on_nonebot_fastapi_app_and_serves_real_http(tmp_path):
    driver = make_driver()
    register_webui(driver, make_runtime(tmp_path))

    assert any(route.path == WEBUI_MOUNT_PATH for route in driver.server_app.routes)

    page = await request(driver.server_app, "/aawarframe/")
    assert page.status_code == 200
    assert "Aa Warframe" in page.text

    script = await request(driver.server_app, "/aawarframe/app.js")
    assert script.status_code == 200
    assert "fetch('api/' + path" in script.text

    session = await request(driver.server_app, "/aawarframe/api/session")
    assert session.status_code == 200
    assert session.json() == {"ok": True}


async def test_webui_rejects_non_loopback_clients_even_with_spoofed_host(tmp_path):
    driver = make_driver()
    register_webui(driver, make_runtime(tmp_path))

    response = await request(
        driver.server_app,
        "/aawarframe/",
        client=("192.0.2.10", 54321),
        headers={"host": "localhost:8080"},
    )
    assert response.status_code == 403


async def test_webui_rejects_non_loopback_host_header(tmp_path):
    driver = make_driver()
    register_webui(driver, make_runtime(tmp_path))

    response = await request(
        driver.server_app,
        "/aawarframe/",
        headers={"host": "192.0.2.10:8080"},
    )
    assert response.status_code == 400


async def test_webui_rejects_cross_origin_requests(tmp_path):
    driver = make_driver()
    register_webui(driver, make_runtime(tmp_path))

    response = await request(
        driver.server_app,
        "/aawarframe/api/session",
        headers={"origin": "http://attacker.example"},
    )
    assert response.status_code == 403


async def test_webui_allows_same_origin_requests(tmp_path):
    driver = make_driver()
    register_webui(driver, make_runtime(tmp_path))

    response = await request(
        driver.server_app,
        "/aawarframe/api/session",
        headers={"origin": "http://127.0.0.1:8080"},
    )
    assert response.status_code == 200


def test_webui_accepts_fastapi_with_client_mixins(tmp_path):
    driver = make_driver()
    driver.type = "fastapi+httpx+websockets"
    register_webui(driver, make_runtime(tmp_path))
    assert any(route.name == "aawarframe-webui" for route in driver.server_app.routes)


def test_webui_rejects_driver_without_fastapi_server(tmp_path):
    driver = SimpleNamespace(type="httpx")
    with pytest.raises(RuntimeError, match="需要 NoneBot FastAPI Driver"):
        register_webui(driver, make_runtime(tmp_path))


def test_webui_registration_is_idempotent(tmp_path):
    driver = make_driver()
    runtime = make_runtime(tmp_path)

    register_webui(driver, runtime)
    register_webui(driver, runtime)

    mounted = [route for route in driver.server_app.routes if route.name == "aawarframe-webui"]
    assert len(mounted) == 1



async def test_group_list_enriches_onebot_group_name_and_avatar(tmp_path, monkeypatch):
    from nonebot_plugin_aawarframe.admin.server import create_app

    class Bot:
        async def get_group_info(self, *, group_id):
            assert group_id == "123456789"
            return {"group_id": 123456789, "group_name": "Warframe Tenno"}

    monkeypatch.setattr("nonebot.get_bots", lambda: {"bot-1": Bot()})
    runtime = SimpleNamespace(
        grq=object(),
        control=SimpleNamespace(groups={"bot-1/123456789": True}),
        config=SimpleNamespace(aawarframe_cache_dir=tmp_path),
        renderer=None,
    )
    app = create_app(runtime, override_dir=tmp_path / "overrides")
    response = await request(app, "/api/groups")

    assert response.status_code == 200
    item = response.json()["items"][0]
    assert item["name"] == "Warframe Tenno"
    assert item["number"] == "123456789"
    assert item["avatar"] == "https://p.qlogo.cn/gh/123456789/123456789/100/"


async def test_group_list_uses_qq_openid_and_never_exposes_it_as_group_number(tmp_path, monkeypatch):
    from nonebot_plugin_aawarframe.admin.server import create_app

    class Bot:
        async def get_group_info(self, *, group_id):
            assert group_id == "opaque-openid"
            return {"group_openid": group_id, "group_name": "Tenno Official Group"}

    monkeypatch.setattr("nonebot.get_bots", lambda: {"app-1": Bot()})
    runtime = SimpleNamespace(
        grq=object(),
        control=SimpleNamespace(groups={"app-1/qq-group:opaque-openid": True}),
        config=SimpleNamespace(aawarframe_cache_dir=tmp_path),
        renderer=None,
    )
    app = create_app(runtime, override_dir=tmp_path / "overrides")
    response = await request(app, "/api/groups")

    assert response.status_code == 200
    item = response.json()["items"][0]
    assert item["name"] == "Tenno Official Group"
    assert item["number"] is None
    assert item["avatar"] is None



async def test_live_preview_capture_returns_zip_with_per_feature_json(tmp_path, monkeypatch):
    import io
    import json
    import zipfile

    from nonebot_plugin_aawarframe.admin import server as admin_server
    from nonebot_plugin_aawarframe.admin.server import create_app

    async def fake_capture(runtime):
        return {
            "fissures": {
                "feature": "fissures",
                "status": "ok",
                "template": "fissures.html",
                "renderer_input": {"title": "虚空裂缝"},
            },
            "riven_analysis": {
                "feature": "riven_analysis",
                "status": "skipped",
                "reason": "需要用户截图",
            },
        }

    monkeypatch.setattr(admin_server, "capture_live_previews", fake_capture)
    runtime = SimpleNamespace(
        grq=object(),
        renderer=SimpleNamespace(
            configure_admin_overrides=lambda _path: None,
            configure_admin_selections=lambda _selections: None,
        ),
        config=SimpleNamespace(aawarframe_cache_dir=tmp_path),
    )
    app = create_app(runtime, override_dir=tmp_path / "overrides")
    transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 12345))
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://127.0.0.1:8080",
        headers={"host": "127.0.0.1:8080"},
    ) as session:
        response = await session.post("/api/previews/capture")

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/zip"
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        assert set(archive.namelist()) == {"manifest.json", "fissures.json", "riven_analysis.json"}
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["summary"] == {"total": 2, "success": 1, "error": 0, "skipped": 1}
        assert json.loads(archive.read("fissures.json"))["renderer_input"]["title"] == "虚空裂缝"
