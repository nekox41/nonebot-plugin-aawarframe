import socket
from types import SimpleNamespace

import anyio
import httpx
import pytest

from nonebot_plugin_aawarframe.admin.server import AdminServer, create_app
from nonebot_plugin_aawarframe.config import RuntimeConfig


def unused_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.mark.asyncio
async def test_webui_waits_until_http_server_is_ready_and_needs_no_password(tmp_path):
    config = RuntimeConfig(aawarframe_cache_dir=tmp_path, aawarframe_admin_port=unused_port())
    runtime = SimpleNamespace(grq=SimpleNamespace(), config=config)
    admin = AdminServer(runtime, config)
    await admin.start()
    try:
        assert admin.server.started is True
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{config.aawarframe_admin_port}") as client:
            page = await client.get("/")
            session = await client.get("/api/session")
        assert page.status_code == 200
        assert "欢迎回来" not in page.text
        assert session.status_code == 200
        assert session.json() == {"ok": True}
    finally:
        await admin.close()
    assert admin.task is None


@pytest.mark.asyncio
async def test_webui_task_isolated_from_anyio_cancel_scope_and_closes_cleanly(tmp_path):
    config = RuntimeConfig(aawarframe_cache_dir=tmp_path, aawarframe_admin_port=unused_port())
    runtime = SimpleNamespace(grq=SimpleNamespace(), config=config)
    admin = AdminServer(runtime, config)
    with anyio.CancelScope() as scope:
        await admin.start()
        assert admin.task is not None and not admin.task.done()
        scope.cancel()
        with anyio.CancelScope(shield=True):
            await admin.close()
    assert admin.task is None


@pytest.mark.asyncio
async def test_unauthenticated_api_is_loopback_only():
    app = create_app(SimpleNamespace(grq=SimpleNamespace()))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://evil.example"
    ) as client:
        response = await client.get("/api/session")
    assert response.status_code == 403
