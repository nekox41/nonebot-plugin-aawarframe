"""Regression tests for the local-only group and subscription admin APIs."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from nonebot_plugin_aawarframe.admin.control import Control
from nonebot_plugin_aawarframe.admin.server import create_app
from nonebot_plugin_aawarframe.models.errors import UserInputError
from nonebot_plugin_aawarframe.subscriptions.store import SubscriptionStore


class MemoryRegistry:
    def __init__(self):
        self.values = {}

    def read_setting(self, key, default):
        return self.values.get(key, (default, 0))

    def write_setting(self, key, value, revision):
        current = self.values.get(key, (None, 0))[1]
        if current != revision:
            raise ValueError("配置已修改，请刷新后重试")
        self.values[key] = (value, revision + 1)
        return revision + 1


def make_runtime(tmp_path, *, subscriptions=None):
    registry = MemoryRegistry()
    control = Control(registry)
    return SimpleNamespace(
        grq=object(),
        control=control,
        subscriptions=subscriptions,
        config=SimpleNamespace(aawarframe_cache_dir=tmp_path),
        renderer=None,
    )


async def request_json(app, method, path, payload=None):
    transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 12345))
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://127.0.0.1:8080",
        headers={"host": "127.0.0.1:8080"},
    ) as client:
        return await client.request(method, path, json=payload)


@pytest.mark.asyncio
async def test_group_list_includes_subscription_counts(tmp_path, monkeypatch):
    store = SubscriptionStore(tmp_path / "subscriptions.sqlite3")
    store.subscribe("bot-1", "qq-group:group1", "10001")
    store.subscribe("bot-1", "qq-group:group1", "10002", "fissure", {"mode": "normal"})
    store.subscribe("bot-1", "qq-group:group2", "10003")
    runtime = make_runtime(tmp_path, subscriptions=SimpleNamespace(store=store))
    runtime.control.set_group("bot-1", "qq-group:group1", True)
    runtime.control.set_group("bot-1", "qq-group:group2", False)

    class Bot:
        type = "QQ"

        async def get_group_info(self, *, group_id):
            return {"group_name": "Tenno " + group_id}

    monkeypatch.setattr("nonebot.get_bots", lambda: {"bot-1": Bot()})
    response = await request_json(create_app(runtime), "GET", "/api/groups")

    assert response.status_code == 200
    items = {item["group_id"]: item for item in response.json()["items"]}
    assert items["qq-group:group1"]["name"] == "Tenno group1"
    assert items["qq-group:group1"]["subscription_count"] == 2
    assert items["qq-group:group2"]["subscription_count"] == 1
    store.close()


@pytest.mark.asyncio
async def test_group_batch_validates_every_target_before_atomic_update(tmp_path):
    runtime = make_runtime(tmp_path)
    runtime.control.set_group("bot-1", "qq-group:first", True)
    runtime.control.set_group("bot-1", "qq-group:second", True)
    revision = runtime.control.groups_revision
    before = dict(runtime.control.groups)
    app = create_app(runtime)

    invalid = await request_json(
        app,
        "PUT",
        "/api/groups/batch",
        {
            "items": [
                {"bot_id": "bot-1", "group_id": "qq-group:first", "enabled": False},
                {"bot_id": "bot-1", "group_id": "missing", "enabled": False},
            ]
        },
    )

    assert invalid.status_code == 404
    assert runtime.control.groups == before
    assert runtime.control.groups_revision == revision

    updated = await request_json(
        app,
        "PUT",
        "/api/groups/batch",
        {
            "items": [
                {"bot_id": "bot-1", "group_id": "qq-group:first", "enabled": False},
                {"bot_id": "bot-1", "group_id": "qq-group:second", "enabled": False},
            ]
        },
    )

    assert updated.status_code == 200
    assert updated.json() == {"ok": True, "updated": 2}
    assert runtime.control.groups == {"bot-1/qq-group:first": False, "bot-1/qq-group:second": False}
    assert runtime.control.groups_revision == revision + 1


@pytest.mark.asyncio
async def test_access_rules_use_revision_checked_control_settings(tmp_path):
    runtime = make_runtime(tmp_path)
    app = create_app(runtime)
    current = await request_json(app, "GET", "/api/access")
    payload = {
        "revision": current.json()["revision"],
        "acl": {
            "allow_users": ["10001"],
            "allow_groups": ["qq-group:group1"],
            "deny_users": ["10002"],
            "deny_groups": [],
        },
    }

    saved = await request_json(app, "PUT", "/api/access", payload)

    assert saved.status_code == 200
    assert saved.json()["revision"] == payload["revision"] + 1
    fetched = await request_json(app, "GET", "/api/access")
    assert fetched.json()["acl"] == payload["acl"]

    stale = await request_json(app, "PUT", "/api/access", payload)
    assert stale.status_code == 409
    assert (await request_json(app, "GET", "/api/access")).json()["acl"] == payload["acl"]


@pytest.mark.asyncio
async def test_subscription_overview_masks_user_ids_and_admin_cancel_is_scoped_to_one_id(
    tmp_path,
):
    store = SubscriptionStore(tmp_path / "subscriptions.sqlite3")
    first, _ = store.subscribe("bot-1", "qq-group:group1", "1234567890")
    second, _ = store.subscribe(
        "bot-1", "qq-group:group1", "9876543210", "fissure", {"mode": "normal"}
    )
    store.set_status(first.id, "目前白天 · 下次黑夜 12-09 02:00")
    runtime = make_runtime(tmp_path, subscriptions=SimpleNamespace(store=store))
    app = create_app(runtime)

    overview = await request_json(app, "GET", "/api/subscriptions")

    assert overview.status_code == 200
    assert overview.json()["total"] == 2
    item = next(row for row in overview.json()["items"] if row["id"] == first.id)
    assert item["user_hint"] == "12***90"
    assert "user_id" not in item
    assert item["status"] == "目前白天 · 下次黑夜 12-09 02:00"
    assert item["label"] == "夜灵平野 · 黑夜前 15 分钟"

    removed = await request_json(app, "DELETE", f"/api/subscriptions/{first.id}")
    missing = await request_json(app, "DELETE", f"/api/subscriptions/{first.id}")

    assert removed.status_code == 200
    assert missing.status_code == 404
    assert [item.id for item in store.all_active()] == [second.id]
    store.close()


@pytest.mark.asyncio
async def test_subscription_create_uses_existing_command_validation(tmp_path):
    handler = AsyncMock(return_value="订阅成功（编号 1）：夜灵平野。")
    service = SimpleNamespace(store=object(), handle=handler)
    runtime = make_runtime(tmp_path, subscriptions=service)
    runtime.control.set_group("bot-1", "qq-group:group1", True)
    response = await request_json(
        create_app(runtime),
        "POST",
        "/api/subscriptions",
        {
            "bot_id": "bot-1",
            "group_id": "qq-group:group1",
            "user_id": "10001",
            "rule": "夜灵",
        },
    )

    assert response.status_code == 200
    handler.assert_awaited_once_with("subscribe", "夜灵", ("bot-1", "qq-group:group1", "10001"))


@pytest.mark.asyncio
async def test_subscription_create_returns_user_facing_validation_error(tmp_path):
    handler = AsyncMock(side_effect=UserInputError("订阅规则无效。"))
    runtime = make_runtime(tmp_path, subscriptions=SimpleNamespace(store=object(), handle=handler))
    runtime.control.set_group("bot-1", "qq-group:group1", True)
    response = await request_json(
        create_app(runtime),
        "POST",
        "/api/subscriptions",
        {
            "bot_id": "bot-1",
            "group_id": "qq-group:group1",
            "user_id": "10001",
            "rule": "not a valid rule",
        },
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "订阅规则无效。"


@pytest.mark.asyncio
async def test_subscription_create_rejects_unknown_group_before_calling_service(tmp_path):
    handler = AsyncMock(return_value="订阅成功")
    runtime = make_runtime(tmp_path, subscriptions=SimpleNamespace(store=object(), handle=handler))
    response = await request_json(
        create_app(runtime),
        "POST",
        "/api/subscriptions",
        {
            "bot_id": "bot-1",
            "group_id": "unknown",
            "user_id": "10001",
            "rule": "夜灵",
        },
    )

    assert response.status_code == 404
    handler.assert_not_awaited()


@pytest.mark.asyncio
async def test_subscription_create_rejects_whitespace_in_user_id(tmp_path):
    handler = AsyncMock(return_value="订阅成功")
    runtime = make_runtime(tmp_path, subscriptions=SimpleNamespace(store=object(), handle=handler))
    runtime.control.set_group("bot-1", "qq-group:group1", True)
    response = await request_json(
        create_app(runtime),
        "POST",
        "/api/subscriptions",
        {
            "bot_id": "bot-1",
            "group_id": "qq-group:group1",
            "user_id": "100 01",
            "rule": "夜灵",
        },
    )

    assert response.status_code == 400
    handler.assert_not_awaited()


@pytest.mark.asyncio
async def test_legacy_group_cannot_be_enabled_or_used_for_new_subscriptions(tmp_path):
    handler = AsyncMock(return_value="订阅成功")
    runtime = make_runtime(
        tmp_path,
        subscriptions=SimpleNamespace(
            store=SimpleNamespace(group_counts=lambda: {}), handle=handler
        ),
    )
    runtime.control.set_group("bot-1", "123456789", True)
    app = create_app(runtime)
    listed = await request_json(app, "GET", "/api/groups")
    assert listed.json()["items"] == []
    changed = await request_json(
        app,
        "PUT",
        "/api/groups",
        {
            "bot_id": "bot-1",
            "group_id": "123456789",
            "enabled": True,
        },
    )
    assert changed.status_code == 404
    created = await request_json(
        app,
        "POST",
        "/api/subscriptions",
        {
            "bot_id": "bot-1",
            "group_id": "123456789",
            "user_id": "10001",
            "rule": "夜灵",
        },
    )
    assert created.status_code == 404
    handler.assert_not_awaited()


@pytest.mark.asyncio
async def test_historical_subscription_is_visible_but_not_active_or_removable(tmp_path):
    store = SubscriptionStore(tmp_path / "subscriptions.sqlite3")
    historical, _ = store.subscribe("bot-1", "qq-group:old", "member-old")
    with store.db:
        store.db.execute(
            "UPDATE subscriptions SET group_id=? WHERE id=?", ("123456789", historical.id)
        )
    runtime = make_runtime(tmp_path, subscriptions=SimpleNamespace(store=store))
    app = create_app(runtime)
    listed = await request_json(app, "GET", "/api/subscriptions")
    assert listed.json()["total"] == 0
    item = listed.json()["items"][0]
    assert item["id"] == historical.id
    assert item["read_only"] is True
    deleted = await request_json(app, "DELETE", f"/api/subscriptions/{historical.id}")
    assert deleted.status_code == 404
    assert len((await request_json(app, "GET", "/api/subscriptions")).json()["items"]) == 1
    store.close()
