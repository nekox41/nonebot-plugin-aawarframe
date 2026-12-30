"""Core API authorization regressions."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from nonebot_plugin_aawarframe import api
from nonebot_plugin_aawarframe.admin.control import Control
from nonebot_plugin_aawarframe.protocols.message import Message, MessageSegment


class MemoryRegistry:
    def __init__(self):
        self.values = {}

    def read_setting(self, key, default):
        return self.values.get(key, (default, 0))

    def write_setting(self, key, value, revision):
        current = self.values.get(key, (None, 0))[1]
        if current != revision:
            raise ValueError("revision conflict")
        self.values[key] = (value, revision + 1)
        return revision + 1


@pytest.mark.asyncio
async def test_query_enforces_global_acl_command_acl_and_group_state(monkeypatch):
    control = Control(MemoryRegistry())
    command = next(item for item in control.settings.commands if item.feature == "help")
    dispatch = AsyncMock(return_value=Message(MessageSegment.text("ok")))
    monkeypatch.setattr(api, "get_runtime", lambda: SimpleNamespace(control=control))
    monkeypatch.setattr(api, "dispatch", dispatch)
    payload = {
        "feature": "help",
        "arguments": "",
        "bot_id": "bot",
        "user_id": "blocked",
        "group_id": "qq-group:group",
    }

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=api.app),
        base_url="http://aawfcore.internal",
    ) as client:
        control.settings.acl.allow_users = ["allowed"]
        response = await client.post("/v1/query", json=payload)
        assert response.status_code == 403

        control.settings.acl.allow_users = []
        command.acl.deny_users = ["blocked"]
        response = await client.post("/v1/query", json=payload)
        assert response.status_code == 403

        command.acl.deny_users = []
        command.enabled = False
        response = await client.post("/v1/query", json=payload)
        assert response.status_code == 403

        command.enabled = True
        control.set_group("bot", "qq-group:group", False)
        response = await client.post("/v1/query", json=payload)
        assert response.status_code == 403

        control.set_group("bot", "qq-group:group", True)
        payload["user_id"] = "allowed"
        response = await client.post("/v1/query", json=payload)
        assert response.status_code == 200

    dispatch.assert_awaited_once_with(
        "help", "", None, subscriber=("bot", "qq-group:group", "allowed")
    )


@pytest.mark.parametrize(
    ("legacy", "owner"),
    [
        ("today_arbitration", "arbitration"),
        ("efficient_arbitration", "arbitration"),
        ("rolled_riven_ranking", "riven_ranking"),
    ],
)
async def test_internal_modes_still_work_but_require_owner_access(monkeypatch, legacy, owner):
    control = Control(MemoryRegistry())
    dispatch = AsyncMock(return_value=Message(MessageSegment.text("ok")))
    monkeypatch.setattr(api, "get_runtime", lambda: SimpleNamespace(control=control))
    monkeypatch.setattr(api, "dispatch", dispatch)
    command = next(c for c in control.settings.commands if c.feature == owner)
    command.acl.allow_users = ["allowed"]
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=api.app), base_url="http://core"
    ) as client:
        query = {"feature": legacy, "bot_id": "bot", "user_id": "other"}
        assert (await client.post("/v1/query", json=query)).status_code == 403
        assert (
            await client.post("/v1/query", json={**query, "user_id": "allowed"})
        ).status_code == 200
    dispatch.assert_awaited_once_with(legacy, "", None, subscriber=None)
