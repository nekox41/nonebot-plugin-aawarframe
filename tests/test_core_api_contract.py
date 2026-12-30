"""Regression tests for the shared HTTP/ASGI response contract."""

import base64
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from nonebot_plugin_aawarframe import api
from nonebot_plugin_aawarframe.protocols.message import Message, MessageSegment


def test_response_segments_keep_order_and_image_payload():
    output = api.pack(
        Message(
            [
                MessageSegment.text("before"),
                MessageSegment.image(b"image"),
                MessageSegment.text("after"),
            ]
        )
    )
    assert output["message_type"] == "mixed"
    assert [segment["type"] for segment in output["segments"]] == [
        "text",
        "image",
        "text",
    ]
    assert base64.b64decode(output["segments"][1]["data_base64"]) == b"image"
    assert api.pack(Message(MessageSegment.text("ok")))["message_type"] == "text"
    assert api.pack(Message(MessageSegment.image(b"image")))["message_type"] == "image"


@pytest.mark.asyncio
async def test_query_serializes_output_and_validates_base64(monkeypatch):
    runtime = SimpleNamespace(
        control=SimpleNamespace(
            settings=SimpleNamespace(commands=[SimpleNamespace(feature="help")]),
            permits_feature=lambda feature, user, group: True,
            group_enabled=lambda bot, group: True,
        )
    )
    dispatch = AsyncMock(return_value=Message(MessageSegment.text("ok")))
    monkeypatch.setattr(api, "get_runtime", lambda: runtime)
    monkeypatch.setattr(api, "dispatch", dispatch)
    payload = {
        "feature": "help",
        "arguments": "",
        "bot_id": "bot",
        "group_id": "group",
        "user_id": "user",
    }
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=api.app), base_url="http://internal"
    ) as client:
        response = await client.post("/v1/query", json=payload)
        assert response.status_code == 200
        assert response.json() == {
            "message_type": "text",
            "segments": [{"type": "text", "text": "ok"}],
        }
        dispatch.assert_awaited_once_with(
            "help",
            "",
            None,
            subscriber=("bot", "group", "user"),
        )
        response = await client.post(
            "/v1/query",
            json={
                **payload,
                "image_base64": "invalid!",
            },
        )
        assert response.status_code == 400
        assert dispatch.await_count == 1
        response = await client.post(
            "/v1/query",
            json={
                **payload,
                "image_base64": "A" * ((api.MAX_IMAGE_BYTES + 2) // 3 * 4 + 32),
            },
        )
        assert response.status_code == 413
        assert dispatch.await_count == 1


@pytest.mark.asyncio
async def test_fissure_api_routes_new_modes_and_retains_legacy_v1(monkeypatch):
    permissions = []
    control = SimpleNamespace(
        settings=SimpleNamespace(commands=[SimpleNamespace(feature="fissures")]),
        group_enabled=lambda bot, group: True,
        permits_feature=lambda feat, user, group: permissions.append(feat) or True,
        route=lambda text, starts, user, group: ("fissures", ""),
    )
    runtime = SimpleNamespace(control=control)
    dispatch = AsyncMock(return_value=Message(MessageSegment.text("ok")))
    monkeypatch.setattr(api, "get_runtime", lambda: runtime)
    monkeypatch.setattr(api, "dispatch", dispatch)
    payload = {"feature": "fissures", "bot_id": "bot", "user_id": "user", "group_id": "qq-group:g"}
    scope = ("bot", "qq-group:g", "user")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=api.app), base_url="http://internal"
    ) as client:
        route = await client.post("/v1/route", json={"text": "/裂缝", "user_id": "user"})
        assert route.json() == {
            "matched": True,
            "feature": "fissures",
            "arguments": "all",
            "fissure_mode": "all",
        }
        result = await client.post("/v1/query", json={**payload, "fissure_mode": "all"})
        assert result.status_code == 200
        dispatch.assert_awaited_with("fissures", "all", None, subscriber=scope)
        result = await client.post("/v1/query", json=payload)
        assert result.status_code == 200
        dispatch.assert_awaited_with(
            "fissures", "", None, subscriber=scope, legacy_fissure_query=True
        )
        for feature in ("fissures", "steel_fissures", "railjack_fissures"):
            result = await client.post(
                "/v1/query", json={**payload, "feature": feature, "arguments": "古纪 捕获"}
            )
            assert result.status_code == 200
            dispatch.assert_awaited_with(
                feature, "古纪 捕获", None, subscriber=scope, legacy_fissure_query=True
            )
        result = await client.post("/v1/query", json={**payload, "arguments": "钢铁"})
        assert result.status_code == 200
        dispatch.assert_awaited_with("fissures", "钢铁", None, subscriber=scope)
        assert set(permissions) == {"fissures"}
        control.permits_feature = lambda *args: False
        count = dispatch.await_count
        for feature in ("fissures", "steel_fissures", "railjack_fissures"):
            result = await client.post("/v1/query", json={**payload, "feature": feature})
            assert result.status_code == 403
        assert dispatch.await_count == count
