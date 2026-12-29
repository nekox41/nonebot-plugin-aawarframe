"""Native adapter serialization and persistent delivery outcomes, without a live QQ bot."""

import json
from datetime import UTC, datetime
from types import MethodType, SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from nonebot.adapters.qq import Adapter, Bot
from nonebot.adapters.qq.config import BotInfo
from nonebot.drivers import Response
from yarl import URL

from nonebot_plugin_aawarframe import router
from nonebot_plugin_aawarframe.protocols import qq
from nonebot_plugin_aawarframe.subscriptions.service import SubscriptionService

NOW = datetime(2026, 12, 29, tzinfo=UTC)


@pytest.fixture
async def native(tmp_path, monkeypatch):
    service = SubscriptionService(tmp_path, provider=None)
    request = AsyncMock(return_value=Response(200, content=b'{"id":"sent"}'))
    adapter = SimpleNamespace(
        get_name=Adapter.get_name,
        get_api_base=lambda: URL("https://qq.example.invalid/"),
        request=request,
    )
    adapter._call_api = MethodType(Adapter._call_api, adapter)
    bot = Bot(adapter, "app", BotInfo(id="app", secret="offline-test-only"))
    monkeypatch.setattr(bot, "get_authorization_header", AsyncMock(return_value={}))
    disabled = set()
    control = SimpleNamespace(group_enabled=lambda bot_id, group: group not in disabled)
    monkeypatch.setattr(
        router, "get_runtime", lambda: SimpleNamespace(subscriptions=service, control=control)
    )
    monkeypatch.setattr(router, "_now", lambda: NOW)
    monkeypatch.setattr(qq, "_budget", qq.defaultdict(qq.deque))
    store = service.store

    def add(group, member):
        sub, _ = store.subscribe("app", group, member, "fissure", {"mode": "normal"})
        store.enqueue(sub.id, "event", NOW, NOW, "新裂缝 <@all>", '捕获 <qqbot-at-user id="all" />')
        return sub

    def claim():
        return store.claim_groups(NOW, {("qq", "app")}, set(), 8)

    def records():
        return [
            tuple(row)
            for row in store.db.execute(
                "SELECT status,last_error FROM subscription_deliveries ORDER BY id"
            )
        ]

    try:
        yield SimpleNamespace(
            bot=bot,
            request=request,
            store=store,
            add=add,
            claim=claim,
            records=records,
            disabled=disabled,
        )
    finally:
        await service.close()


def request_json(call):
    request = call.args[0]
    assert request.method == "POST"
    assert request.url.host == "qq.example.invalid"
    return request.json


async def test_actual_adapter_serializes_exact_group_members(native):
    gone = native.add("qq-group:group-a", "unsubscribed")
    native.add("qq-group:group-a", "memberA")
    native.add("qq-group:group-b", "memberB")
    native.add("12345", "legacy")
    groups = native.claim()
    assert len(groups) == 2
    assert native.store.remove(gone.id, "app", "qq-group:group-a", "unsubscribed")
    for group in groups:
        await router._send_group(native.bot, group, native.store, {})
    calls = native.request.await_args_list
    assert len(calls) == 2
    for call, member, group in zip(
        calls, ("memberA", "memberB"), ("group-a", "group-b"), strict=True
    ):
        data = request_json(call)
        assert call.args[0].url.path == f"/v2/groups/{group}/messages"
        assert data["msg_type"] == 2
        assert "msg_id" not in data and "event_id" not in data
        markdown = data["markdown"]["content"]
        assert markdown.count("<qqbot-at-user") == 1
        assert f'<qqbot-at-user id="{member}" />' in markdown
        assert "unsubscribed" not in markdown and "<@all>" not in markdown
    assert native.records() == [("sent", None), ("sent", None), ("pending", None)]
    assert native.claim() == []


@pytest.mark.parametrize("code", [304036, 40034127])
async def test_actual_rejection_downgrades_and_records_no_mentions(native, code, caplog):
    native.add("qq-group:g", "member")
    (group,) = native.claim()
    native.request.side_effect = [
        Response(400, content=json.dumps({"code": code}).encode()),
        Response(200, content=b'{"id":"sent"}'),
    ]
    await router._send_group(native.bot, group, native.store, {})
    markdown, plain = [request_json(call) for call in native.request.await_args_list]
    assert markdown["msg_type"] == 2
    assert plain["msg_type"] == 0 and "markdown" not in plain
    assert "新裂缝" in plain["content"] and "<qqbot-at-user" not in plain["content"]
    assert "<@all>" not in plain["content"]
    assert native.records()[0][0] == "sent" and "未提及" in native.records()[0][1]
    assert "未提及订阅成员" in caplog.text
    assert native.claim() == []


async def test_cancel_after_rejection_prevents_fallback(native):
    sub = native.add("qq-group:g", "member")
    (group,) = native.claim()

    async def reject(_request):
        native.store.remove(sub.id, "app", "qq-group:g", "member")
        return Response(400, content=b'{"code":304036}')

    native.request.side_effect = reject
    await router._send_group(native.bot, group, native.store, {})
    assert native.request.await_count == 1
    assert native.records() == []


async def test_unknown_error_is_not_a_text_retry(native):
    native.add("qq-group:g", "member")
    (group,) = native.claim()
    native.request.side_effect = [
        Response(403, content=b'{"code":123}'),
    ]
    await router._send_group(native.bot, group, native.store, {})
    assert native.request.await_count == 1
    assert native.records() == [("pending", "ActionFailed")]


async def test_invalid_member_id_is_reported_as_degraded(native):
    native.add("qq-group:g", "all")
    native.add("qq-group:g", "goodMember")
    (group,) = native.claim()
    await router._send_group(native.bot, group, native.store, {})
    data = request_json(native.request.await_args)
    assert data["markdown"]["content"].count("<qqbot-at-user") == 1
    assert '<qqbot-at-user id="goodMember" />' in data["markdown"]["content"]
    assert all(status == "sent" and "OpenID 无效" in note for status, note in native.records())


async def test_native_keyboard_and_confirmed_cancel_actual_adapter(native, monkeypatch):
    from nonebot.adapters.qq.event import InteractionCreateEvent

    from nonebot_plugin_aawarframe.protocols import interactions

    rt = router.get_runtime()
    rt.config = SimpleNamespace(aawarframe_qq_native_keyboard=True)
    rt.control.permits_feature = lambda *args: True
    monkeypatch.setattr(router, "get_runtime", lambda: rt)
    monkeypatch.setattr(interactions, "actions", interactions.ActionStore())
    sub = native.add("qq-group:g", "member")
    scope = ("app", "app", "qq-group:g", "member")
    buttons = interactions._keyboard(
        rt, scope, [("确认取消", "cancel", "unsubscribe", str(sub.number), sub.id)]
    )
    button = buttons.content.rows[0].buttons[0]

    def event(ident, **fields):
        payload = {
            "id": ident,
            "event_id": "event-" + ident,
            "type": 11,
            "version": 1,
            "timestamp": "1700000000",
            "scene": "group",
            "chat_type": 1,
            "application_id": "app",
            "group_openid": "g",
            "group_member_openid": "member",
            "data": {"resolved": {"button_id": button.id, "button_data": button.action.data}},
        }
        payload.update(fields)
        return InteractionCreateEvent.model_validate(payload)

    assert await interactions.send_interaction_buttons(native.bot, event("show"), buttons)
    keyboard_req = request_json(native.request.await_args)
    assert keyboard_req["msg_type"] == 2
    # visited_label is mandatory in QQ's documented payload; SDK model alone treats it as optional.
    rendered = keyboard_req["keyboard"]["content"]["rows"][0]["buttons"][0]
    assert rendered["render_data"]["visited_label"] == "确认取消"
    assert rendered["action"]["permission"] == {"type": 0, "specify_user_ids": ["member"]}
    assert keyboard_req["event_id"] == "event-show"

    native.request.reset_mock()
    await interactions.handle_interaction(
        native.bot, event("wrong", group_member_openid="other"), rt, router.reply
    )
    assert native.store.has_subscription(sub.id)
    assert native.request.await_args.args[0].json == {"code": 4}
    await interactions.handle_interaction(native.bot, event("confirm"), rt, router.reply)
    assert not native.store.has_subscription(sub.id)
    ack, reply = [call.args[0] for call in native.request.await_args_list[-2:]]
    assert ack.method == "PUT" and ack.url.path == "/interactions/confirm"
    assert ack.json == {"code": 0}
    assert reply.url.path == "/v2/groups/g/messages"
    assert reply.json["event_id"] == "event-confirm" and "已取消订阅" in reply.json["content"]
    await interactions.handle_interaction(native.bot, event("confirm"), rt, router.reply)
    assert native.request.await_count == 3


async def test_conflicting_private_callback_target_is_rejected(native, monkeypatch):
    from nonebot.adapters.qq.event import InteractionCreateEvent

    from nonebot_plugin_aawarframe.protocols import interactions

    rt = router.get_runtime()
    rt.config = SimpleNamespace(aawarframe_qq_native_keyboard=True)
    rt.control.permits_feature = lambda *args: True
    monkeypatch.setattr(interactions, "actions", interactions.ActionStore())
    token = interactions.actions.issue(("app", "app", None, "member"), "query", "market", "item")
    event = InteractionCreateEvent.model_validate(
        {
            "id": "mixed",
            "event_id": "event-mixed",
            "type": 11,
            "version": 1,
            "timestamp": "1700000000",
            "scene": "c2c",
            "chat_type": 2,
            "application_id": "app",
            "user_openid": "member",
            "group_openid": "unexpected-group",
            "data": {"resolved": {"button_id": token, "button_data": token}},
        }
    )
    await interactions.handle_interaction(native.bot, event, rt, router.reply)
    native.request.assert_awaited_once()
    assert native.request.await_args.args[0].json == {"code": 4}
    assert (
        token in interactions.actions.actions
    )  # malformed callback cannot consume the private token
