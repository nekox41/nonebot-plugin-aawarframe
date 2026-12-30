"""QQ official session and media regression after single-package conversion."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from nonebot_plugin_aawarframe import router
from nonebot_plugin_aawarframe.protocols.message import Message as CoreMessage
from nonebot_plugin_aawarframe.protocols.message import MessageSegment as CoreSegment

qq = pytest.importorskip("nonebot.adapters.qq")
GroupMessageCreateEvent = qq.GroupMessageCreateEvent
Message = qq.Message
MessageSegment = qq.MessageSegment

GROUP = "g_openid-example_1234"
MEMBER = "m_openid-example_4567"


def bot():
    return SimpleNamespace(
        self_id="app-id",
        type="QQ",
        send=AsyncMock(),
        send_to_group=AsyncMock(),
        send_to_channel=AsyncMock(),
    )


def test_group_event_identity():
    event = GroupMessageCreateEvent.model_validate(
        {
            "id": "official-message-id",
            "content": "订阅 夜灵",
            "timestamp": "2026-11-19T09:00:00+08:00",
            "author": {
                "id": "author",
                "username": "player",
                "bot": False,
                "member_openid": MEMBER,
                "member_role": "member",
            },
            "group_id": "legacy-group-id",
            "group_openid": GROUP,
            "message_type": 0,
            "mentions": [],
            "attachments": [],
        }
    )
    assert router.session(bot(), event) == ("app-id", "qq-group:" + GROUP, MEMBER)


def test_qq_pagination():
    result = router.convert(
        CoreMessage(
            [
                CoreSegment.text("卡片"),
                CoreSegment.image(b"image1"),
                CoreSegment.image(b"image2"),
                CoreSegment.at(MEMBER),
            ]
        ),
        "qq",
    )
    assert len(result) == 2
    assert [seg.type for seg in result[0]] == ["text", "file_image"]
    assert [seg.type for seg in result[1]] == ["file_image", "mention_user"]


@pytest.mark.asyncio
async def test_media_and_quote(monkeypatch):
    monkeypatch.setattr(
        "nonebot_plugin_aawarframe.media_qq.download_image", AsyncMock(return_value=b"picture")
    )
    image = MessageSegment.image("https://gchat.qpic.cn/myimage")
    event = SimpleNamespace(get_message=lambda: Message([image]), get_reply_message=lambda: None)
    assert await router.read_image(bot(), event) == b"picture"
    quoted = SimpleNamespace(
        get_message=lambda: Message(MessageSegment.text("分析")),
        get_reply_message=lambda: Message([image]),
    )
    assert await router.read_image(bot(), quoted) == b"picture"


def test_legacy_subscription_never_claimed(tmp_path):
    from datetime import datetime, timedelta, timezone

    from nonebot_plugin_aawarframe.subscriptions.store import SubscriptionStore

    store = SubscriptionStore(tmp_path / "subscriptions.sqlite3")
    now = datetime.now(timezone.utc)
    legacy, _ = store.subscribe("app", "1234", "3456")
    official, _ = store.subscribe("app", "qq-group:1234", "member")
    store.enqueue(legacy.id, "event", now, now)
    store.enqueue(official.id, "event", now, now)
    assert [sub.id for sub in store.all_active()] == [official.id]
    groups = store.claim_groups(now, {("qq", "app"), ("legacy", "app")}, set(), 2)
    assert len(groups) == 1 and groups[0][0].subscription_id == official.id
    # The old row stays readable in its original user scope, never in the QQ
    # polling/sending set. Reopening must not migrate, delete or activate it.
    assert store.has_subscription(legacy.id)
    assert store.list_for("app", "1234", "3456") == [legacy]
    assert not store.remove_number(legacy.number, "app", "qq-group:1234", "3456")
    store.close()

    reopened = SubscriptionStore(tmp_path / "subscriptions.sqlite3")
    try:
        assert reopened.list_for("app", "1234", "3456") == [legacy]
        assert reopened.list_for("app", "qq-group:1234", "member") == [official]
        assert [sub.id for sub in reopened.all_active()] == [official.id]
        retries = reopened.claim_groups(
            now + timedelta(seconds=61), {("qq", "app"), ("legacy", "app")}, set(), 2
        )
        assert len(retries) == 1
        assert [item.subscription_id for item in retries[0]] == [official.id]
        assert reopened.has_subscription(legacy.id)
    finally:
        reopened.close()


def test_subscription_store_has_no_unscoped_admin_operations():
    from nonebot_plugin_aawarframe.subscriptions.store import SubscriptionStore

    for name in ("all_active_with_status", "group_counts", "remove_admin"):
        assert not hasattr(SubscriptionStore, name)


def test_duplicate_message_scope_isolated():
    first = SimpleNamespace(id="same", group_openid=GROUP, get_user_id=lambda: MEMBER)
    second = SimpleNamespace(id="same", group_openid="another", get_user_id=lambda: MEMBER)
    assert router.first_event(bot(), first, "command")
    assert not router.first_event(bot(), first, "command")
    assert router.first_event(bot(), second, "command")
