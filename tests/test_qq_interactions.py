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


def test_fissure_picker_preserves_scope_filters_and_subscription(monkeypatch):
    monkeypatch.setattr(mod, "actions", mod.ActionStore())
    rt = runtime()
    scope = ("app", "bot", "qq-group:group", "user")
    keyboard = mod.interaction_buttons(
        rt, "bot", "qq-group:group", "user", "fissures", "古纪 地球 捕获", app_id="app"
    )
    buttons = [button for row in keyboard.content.rows for button in row.buttons]
    tokens = {button.render_data.label: button.action.data for button in buttons}
    assert mod.actions.actions[tokens["钢铁裂缝"]].arguments == "古纪 捕获 地球"
    assert mod.actions.actions[tokens["订阅"]].arguments == "裂缝 古纪 捕获 地球"
    picker = mod.actions.actions[tokens["筛任务"]]
    assert picker.kind == "picker"
    label, menu = mod.fissure_picker(rt, scope, picker.feature, picker.arguments)
    assert label == "任务"
    assert len(menu.content.rows) <= 5
    choices = [button for row in menu.content.rows for button in row.buttons]
    clear = next(button for button in choices if button.render_data.label == "不限任务")
    assert mod.actions.actions[clear.action.data].arguments == "古纪 地球"
    next_page = next(button for button in choices if button.render_data.label == "下一页")
    action = mod.actions.actions[next_page.action.data]
    _, menu = mod.fissure_picker(rt, scope, action.feature, action.arguments)
    assert len(menu.content.rows) <= 5
    assert any(
        button.render_data.label == "上一页" for row in menu.content.rows for button in row.buttons
    )
