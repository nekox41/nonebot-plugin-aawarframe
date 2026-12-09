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
    app = create_app(runtime)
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
    app = create_app(runtime)
    response = await request(app, "/api/groups")

    assert response.status_code == 200
    item = response.json()["items"][0]
    assert item["name"] == "Tenno Official Group"
    assert item["number"] is None
    assert item["avatar"] is None




async def test_ocr_status_monitor_uses_safe_python_path_and_reports_models(tmp_path, monkeypatch):
    import json
    import sys

    from nonebot_plugin_aawarframe.admin.server import create_app
    from nonebot_plugin_aawarframe.config import RuntimeConfig

    modules = {
        "PIL": "Pillow", "cv2": "opencv-python-headless", "numpy": "numpy",
        "rapidocr": "rapidocr", "onnxruntime": "onnxruntime",
    }
    dependencies = {
        module: {"package": package, "installed": True, "version": "1.0"}
        for module, package in modules.items()
    }

    class Child:
        returncode = 0
        async def communicate(self):
            return json.dumps({"python":"3.12.1","executable":sys.executable,
                               "dependencies":dependencies}).encode(), b""
        async def wait(self):
            return None

    calls = []
    async def fake_spawn(*args, **kwargs):
        calls.append(args)
        return Child()

    monkeypatch.setattr("nonebot_plugin_aawarframe.admin.server.asyncio.create_subprocess_exec", fake_spawn)
    runtime = SimpleNamespace(
        grq=object(), config=RuntimeConfig(), ocr=SimpleNamespace(process=None, errors=[])
    )
    app = create_app(runtime)
    transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 12345))
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1",
                                 headers={"host":"127.0.0.1"}) as client:
        response = await client.get("/api/ocr/status")
    assert response.status_code == 200
    data = response.json()
    assert calls[0][0] == sys.executable and calls[0][1] == "-P"
    assert "importlib.import_module" in calls[0][3]
    assert data["python"]["available"] and data["state"] == "stopped"
    assert data["ready"] is True
    assert len(data["models"]) == 4
    assert all(item["exists"] and item["verified"] for item in data["models"])

async def test_group_list_rejects_untrusted_avatar_urls(tmp_path, monkeypatch):
    from nonebot_plugin_aawarframe.admin.server import create_app

    class Bot:
        async def get_group_info(self, *, group_id):
            return {
                "group_id": group_id,
                "group_name": "Warframe Tenno",
                "group_avatar": "https://attacker.example/avatar.png",
            }

    monkeypatch.setattr("nonebot.get_bots", lambda: {"bot-1": Bot()})
    runtime = SimpleNamespace(
        grq=object(),
        control=SimpleNamespace(groups={"bot-1/123456789": True}),
        config=SimpleNamespace(aawarframe_cache_dir=tmp_path),
        renderer=None,
    )
    response = await request(create_app(runtime), "/api/groups")

    assert response.status_code == 200
    assert response.json()["items"][0]["avatar"] is None


async def test_webui_csp_allows_only_known_qq_avatar_hosts(tmp_path):
    from nonebot_plugin_aawarframe.admin.server import create_app

    response = await request(create_app(SimpleNamespace(grq=object())), "/api/session")
    policy = response.headers["content-security-policy"]

    assert "https://p.qlogo.cn" in policy
    assert "https://gchat.qpic.cn" in policy
    assert "https://q.qlogo.cn" in policy
    img_sources = next(
        directive.strip().split()[1:]
        for directive in policy.split(";")
        if directive.strip().startswith("img-src ")
    )
    assert img_sources == [
        "'self'",
        "data:",
        "https://p.qlogo.cn",
        "https://gchat.qpic.cn",
        "https://q.qlogo.cn",
    ]
    assert "https:" not in img_sources

