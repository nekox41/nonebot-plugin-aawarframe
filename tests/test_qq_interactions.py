from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from nonebot_plugin_aawarframe.protocols import interactions as mod


def runtime(*, enabled=True):
    return SimpleNamespace(
        config=SimpleNamespace(aawarframe_qq_native_keyboard=enabled),
        control=SimpleNamespace(
            group_enabled=lambda bot, group: True,
            permits_feature=lambda feature, user, group: True,
        ),
        subscriptions=SimpleNamespace(store=SimpleNamespace(remove=lambda *args: True)),
    )


def event(token, *, actor="user", app="app", group="group", interaction="id"):
    from nonebot.adapters.qq.event import InteractionCreateEvent

    return InteractionCreateEvent.model_validate(
        {
            "id": interaction,
            "event_id": "event",
            "type": 11,
            "version": 1,
            "timestamp": "1700000000",
            "scene": "group",
            "chat_type": 1,
            "application_id": app,
            "group_openid": group,
            "group_member_openid": actor,
            "data": {"resolved": {"button_id": token, "button_data": token}},
        }
    )


def test_opt_in_and_query_actions(monkeypatch):
    monkeypatch.setattr(mod, "actions", mod.ActionStore())
    params = ("bot", "qq-group:group", "user", "fissures", "")
    assert mod.interaction_buttons(runtime(enabled=False), *params, app_id="app") is None
    result = mod.interaction_buttons(runtime(), *params, app_id="app")
    assert sum(len(row.buttons) for row in result.content.rows) == 6
    first = result.content.rows[0].buttons[0]
    assert first.action.permission.specify_user_ids == ["user"]
    assert first.action.type == 1
    assert first.action.data.startswith(mod.PREFIX)
    assert (
        mod.interaction_buttons(
            runtime(), "bot", "qq-channel:channel", "user", "fissures", "", app_id="app"
        )
        is None
    )


def test_action_store_is_bound_and_expires():
    current = [0.0]
    store = mod.ActionStore(clock=lambda: current[0])
    scope = ("app", "bot", "qq-group:group", "user")
    token = store.issue(scope, "query", "market", "anything")
    assert store.take(token, ("app", "bot", "qq-group:other", "user")) is None
    assert store.take(token, ("app", "bot", "qq-group:group", "other")) is None
    assert store.take(token, ("other", "bot", "qq-group:group", "user")) is None
    assert store.take(token, scope).arguments == "anything"
    assert store.take(token, scope) is None
    token = store.issue(scope, "query", "market", "anything")
    current[0] += mod.TTL + 1
    assert store.take(token, scope) is None


@pytest.mark.asyncio
async def test_cancel_is_stable_scoped_and_one_use(monkeypatch):
    monkeypatch.setattr(mod, "actions", mod.ActionStore())
    scope = ("app", "bot", "qq-group:group", "user")
    token = mod.actions.issue(scope, "cancel", "unsubscribe", "1", 781)
    bot = SimpleNamespace(
        self_id="bot", bot_info=SimpleNamespace(id="app"), put_interaction=AsyncMock()
    )
    rt = runtime()
    removed = []
    rt.subscriptions.store.remove = lambda *args: removed.append(args) or True
    reply = AsyncMock()
    await mod.handle_interaction(bot, event(token, actor="other", interaction="wrong"), rt, reply)
    assert removed == []
    bot.put_interaction.assert_awaited_with(interaction_id="wrong", code=4)
    await mod.handle_interaction(bot, event(token), rt, reply)
    assert removed == [(781, "bot", "qq-group:group", "user")]
    await mod.handle_interaction(bot, event(token), rt, reply)
    await mod.handle_interaction(bot, event(token, interaction="again"), rt, reply)
    assert len(removed) == 1
    assert reply.await_count == 1


@pytest.mark.asyncio
async def test_callback_rechecks_permission(monkeypatch):
    monkeypatch.setattr(mod, "actions", mod.ActionStore())
    token = mod.actions.issue(
        ("app", "bot", "qq-group:group", "user"), "cancel", "unsubscribe", "1", 1
    )
    bot = SimpleNamespace(
        self_id="bot", bot_info=SimpleNamespace(id="app"), put_interaction=AsyncMock()
    )
    rt = runtime()
    rt.control.permits_feature = lambda *args: False
    reply = AsyncMock()
    await mod.handle_interaction(bot, event(token), rt, reply)
    bot.put_interaction.assert_awaited_once_with(interaction_id="id", code=4)
    reply.assert_not_awaited()


@pytest.mark.parametrize(
    ("argument", "expected_count", "expected_modes", "expected_rules"),
    [
        ("", 6, {"普通", "钢铁", "九重天"}, {"裂缝", "钢铁裂缝", "九重天"}),
        ("普通", 4, {"", "钢铁", "九重天"}, {"裂缝"}),
        ("STEEL", 4, {"", "普通", "九重天"}, {"钢铁裂缝"}),
        ("九重天", 4, {"", "普通", "钢铁"}, {"九重天"}),
    ],
)
def test_fissure_mode_buttons_and_subscription_rules(
    monkeypatch, argument, expected_count, expected_modes, expected_rules
):
    monkeypatch.setattr(mod, "actions", mod.ActionStore())
    rt = runtime()
    scope = ("app", "bot", "qq-group:group", "user")
    keyboard = mod.interaction_buttons(
        rt, "bot", "qq-group:group", "user", "fissures", argument, app_id="app"
    )
    buttons = [button for row in keyboard.content.rows for button in row.buttons]
    actions = [mod.actions.actions[button.action.data] for button in buttons]
    assert len(actions) == expected_count
    assert all(action.scope == scope for action in actions)
    assert {a.arguments for a in actions if a.kind == "query"} == expected_modes
    assert all(a.feature == "fissures" for a in actions if a.kind == "query")
    assert {a.arguments for a in actions if a.kind == "preview"} == expected_rules
    assert all(a.feature == "subscribe" for a in actions if a.kind == "preview")


def test_fissure_buttons_do_not_create_old_queries_or_unauthorized_subscriptions(monkeypatch):
    monkeypatch.setattr(mod, "actions", mod.ActionStore())
    rt = runtime()
    assert (
        mod.interaction_buttons(
            rt, "bot", "qq-group:group", "user", "fissures", "古纪 地球 捕获", app_id="app"
        )
        is None
    )
    for feature in ("steel_fissures", "railjack_fissures"):
        assert (
            mod.interaction_buttons(rt, "bot", "qq-group:group", "user", feature, "", app_id="app")
            is None
        )
    keyboard = mod.interaction_buttons(rt, "bot", None, "user", "fissures", "", app_id="app")
    assert sum(len(row.buttons) for row in keyboard.content.rows) == 3
    rt.control.permits_feature = lambda feature, user, group: feature != "subscribe"
    keyboard = mod.interaction_buttons(
        rt, "bot", "qq-group:group", "user", "fissures", "", app_id="app"
    )
    assert sum(len(row.buttons) for row in keyboard.content.rows) == 3
    rt.control.permits_feature = lambda *args: False
    assert (
        mod.interaction_buttons(rt, "bot", "qq-group:group", "user", "fissures", "", app_id="app")
        is None
    )


async def test_fissure_mode_callback_keeps_new_query_scope(monkeypatch):
    from nonebot_plugin_aawarframe.commands import router
    from nonebot_plugin_aawarframe.protocols.message import Message, MessageSegment

    monkeypatch.setattr(mod, "actions", mod.ActionStore())
    rt = runtime()
    board = mod.interaction_buttons(
        rt, "bot", "qq-group:group", "user", "fissures", "", app_id="app"
    )
    tokens = {b.render_data.label: b.action.data for row in board.content.rows for b in row.buttons}
    dispatch = AsyncMock(return_value=Message(MessageSegment.image(b"jpeg")))
    monkeypatch.setattr(router, "dispatch", dispatch)
    monkeypatch.setattr(mod, "send_interaction_buttons", AsyncMock(return_value=True))
    bot = SimpleNamespace(
        self_id="bot", bot_info=SimpleNamespace(id="app"), put_interaction=AsyncMock()
    )
    reply = AsyncMock()
    await mod.handle_interaction(bot, event(tokens["钢铁"]), rt, reply)
    dispatch.assert_awaited_once_with(
        "fissures", "钢铁", subscriber=("bot", "qq-group:group", "user")
    )
    bot.put_interaction.assert_awaited_once_with(interaction_id="id", code=0)
    assert reply.await_args.kwargs["feature"] == "fissures"


@pytest.mark.parametrize(
    ("feature", "arguments", "expected"),
    [
        ("arbitration", "今日", {"当前": "", "高效": "高效"}),
        (
            "riven_ranking",
            "已洗 2 热度",
            {
                "上一页": "已洗 1 热度",
                "下一页": "已洗 3 热度",
                "按价格": "已洗 1",
                "未洗": "1 热度",
            },
        ),
        ("riven_ranking", "", {"下一页": "2", "按热度": "1 热度", "已洗": "已洗 1"}),
    ],
)
def test_consolidated_query_buttons_use_only_primary_feature(
    monkeypatch, feature, arguments, expected
):
    monkeypatch.setattr(mod, "actions", mod.ActionStore())
    board = mod.interaction_buttons(
        runtime(), "bot", "qq-group:group", "user", feature, arguments, app_id="app"
    )
    buttons = {
        b.render_data.label: mod.actions.actions[b.action.data]
        for row in board.content.rows
        for b in row.buttons
    }
    assert {name: a.arguments for name, a in buttons.items() if a.kind == "query"} == expected
    assert all(a.feature == feature for a in buttons.values() if a.kind == "query")
    if feature == "arbitration":
        assert (
            buttons["订阅仲裁"].feature == "subscribe" and buttons["订阅仲裁"].arguments == "仲裁"
        )
