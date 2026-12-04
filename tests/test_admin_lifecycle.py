import asyncio
import contextvars
from types import SimpleNamespace

import pytest

from nonebot_plugin_aawarframe.admin import server as admin_module


class FakeUvicornServer:
    instances = []
    start_error = None
    observed_context = None

    def __init__(self, config):
        self.config = config
        self.started = False
        self.should_exit = False
        self.stopped = asyncio.Event()
        type(self).instances.append(self)

    async def serve(self):
        if type(self).start_error:
            raise type(self).start_error
        if type(self).observed_context is not None:
            type(self).observed_context.append(test_context.get())
        self.started = True
        while not self.should_exit:
            await asyncio.sleep(0.001)


test_context = contextvars.ContextVar('test_context', default='empty-context')


@pytest.fixture
def fake_server(monkeypatch):
    FakeUvicornServer.instances.clear()
    FakeUvicornServer.start_error = None
    FakeUvicornServer.observed_context = []
    monkeypatch.setattr(admin_module, "EmbeddedServer", FakeUvicornServer)
    return FakeUvicornServer


def runtime_config(tmp_path, host="127.0.0.1"):
    return SimpleNamespace(
        aawarframe_cache_dir=tmp_path,
        aawarframe_admin_host=host,
        aawarframe_admin_port=18443,
    )


async def test_admin_server_waits_for_uvicorn_start_and_closes_cleanly(tmp_path, fake_server):
    admin = admin_module.AdminServer(SimpleNamespace(grq=object()), runtime_config(tmp_path))
    test_context.set('nonebot-context')
    await admin.start()
    assert FakeUvicornServer.observed_context == ['empty-context']
    assert admin.task is not None
    assert admin.server.started is True
    assert not (tmp_path / "admin" / "password").exists()
    await admin.close()
    assert admin.task is None
    assert admin.server is None
    assert FakeUvicornServer.instances[0].should_exit is True


async def test_admin_server_reports_startup_failure(tmp_path, fake_server):
    FakeUvicornServer.start_error = OSError("port already in use")
    admin = admin_module.AdminServer(SimpleNamespace(grq=object()), runtime_config(tmp_path))
    with pytest.raises(OSError, match="port already in use"):
        await admin.start()
    assert admin.task is None
    assert admin.server is None


async def test_admin_server_binds_loopback_even_if_config_requests_public_host(tmp_path, fake_server):
    admin = admin_module.AdminServer(
        SimpleNamespace(grq=object()), runtime_config(tmp_path, host="0.0.0.0")
    )
    await admin.start()
    assert admin.server.config.host == "127.0.0.1"
    await admin.close()


async def test_admin_close_tolerates_an_already_cancelled_uvicorn_task(tmp_path, fake_server):
    admin = admin_module.AdminServer(SimpleNamespace(grq=object()), runtime_config(tmp_path))
    await admin.start()
    task = admin.task
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)

    await admin.close()

    assert admin.task is None
    assert admin.server is None
