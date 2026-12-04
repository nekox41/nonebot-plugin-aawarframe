import httpx
import nonebot
import pytest
from fastapi import FastAPI

from nonebot_plugin_aawarframe.admin import server as admin_module


def runtime_config(tmp_path):
    from types import SimpleNamespace

    return SimpleNamespace(aawarframe_cache_dir=tmp_path)


async def test_admin_server_mounts_webui_on_nonebot_fastapi_driver(tmp_path):
    driver = nonebot.get_driver()
    assert isinstance(driver, admin_module.FastAPIDriver)
    assert isinstance(driver.server_app, FastAPI)

    admin = admin_module.AdminServer(
        runtime=type("Runtime", (), {"grq": object()})(),
        config=runtime_config(tmp_path),
    )
    admin.start(driver)
    admin.start(driver)  # Registration must be idempotent.

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=driver.server_app),
        base_url="http://127.0.0.1",
    ) as client:
        page = await client.get("/")
        assert page.status_code == 200
        assert "AaWarframe" in page.text or "WARFRAME" in page.text


async def test_webui_rejects_non_fastapi_driver(tmp_path):
    admin = admin_module.AdminServer(
        runtime=type("Runtime", (), {"grq": object()})(),
        config=runtime_config(tmp_path),
    )
    with pytest.raises(RuntimeError, match="需要 NoneBot2 FastAPI Driver"):
        admin.start(object())


async def test_webui_mount_preserves_loopback_only_access(tmp_path):
    driver = nonebot.get_driver()
    admin = admin_module.AdminServer(
        runtime=type("Runtime", (), {"grq": object()})(),
        config=runtime_config(tmp_path),
    )
    admin.start(driver)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(
            app=driver.server_app,
            client=("192.0.2.10", 12345),
        ),
        base_url="http://127.0.0.1",
    ) as client:
        response = await client.get("/")
        assert response.status_code == 403
