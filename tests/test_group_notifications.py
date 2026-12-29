"""Exercise the real SQLite outbox, scheduler and adapter message conversion offline."""

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from nonebot_plugin_aawarframe import router
from nonebot_plugin_aawarframe.commands import router as commands
from nonebot_plugin_aawarframe.models.common import Snapshot
from nonebot_plugin_aawarframe.subscriptions.service import SubscriptionService

NOW = datetime(2026, 12, 12, tzinfo=UTC)


@pytest.fixture
async def env(tmp_path, monkeypatch):
    renderer = SimpleNamespace(render=AsyncMock(return_value=[b"shared"]))
    service = SubscriptionService(tmp_path, provider=None, renderer=renderer)
    ob = SimpleNamespace(type="OneBot V11", self_id="7", send_group_msg=AsyncMock())
    qq = SimpleNamespace(
        type="QQ", self_id="7", send_to_group=AsyncMock(), send_to_channel=AsyncMock()
    )
    disabled = set()
    runtime = SimpleNamespace(
        subscriptions=service,
        control=SimpleNamespace(group_enabled=lambda bot, group: group not in disabled),
    )
    clock = [NOW]
    monkeypatch.setattr(router, "_now", lambda: clock[0])
    monkeypatch.setattr(router, "get_runtime", lambda: runtime)
    monkeypatch.setattr(commands, "get_runtime", lambda: runtime)
    monkeypatch.setattr(router, "get_bots", lambda: {"ob": ob, "qq": qq})
    store = service.store

    def add(group, user, event="night"):
        sub, _ = store.subscribe("7", group, user)
        store.enqueue(sub.id, event, NOW, NOW)
        return sub

    def statuses():
        return [
            row[0]
            for row in store.db.execute("SELECT status FROM subscription_deliveries ORDER BY id")
        ]

    try:
        yield SimpleNamespace(
            db_path=tmp_path / "subscriptions.sqlite3",
            service=service,
            store=store,
            renderer=renderer,
            ob=ob,
            qq=qq,
            add=add,
            disabled=disabled,
            clock=clock,
            statuses=statuses,
        )
    finally:
        await service.close()


async def drain(monkeypatch, on_idle=None):
    # Stop at the scheduler's idle boundary without waiting for the five-second poll.
    class Idle(Exception):
        pass

    async def idle(_):
        if not on_idle or not on_idle():
            raise Idle

    with monkeypatch.context() as patch:
        patch.setattr(router.asyncio, "sleep", idle)
        async with asyncio.timeout(3):
            with pytest.raises(Idle):
                await router.notifications()


def mentions(call):
    return [
        seg.data.get("qq", seg.data.get("user_id"))
        for seg in call.kwargs["message"]
        if seg.type in ("at", "mention_user")
    ]


async def test_filter_then_group_market_order(env, monkeypatch):
    service = env.service
    service._market_labels = {"x": "物品"}
    service._market_orders["x"] = []
    for group, user, name, price in [
        ("100", "11", "alice", 50),
        ("100", "11", "bob", 60),
        ("100", "12", "carol", 70),
        ("100", "13", "other", 20),
        ("qq-group:100", "openid", "dave", 80),
    ]:
        sub, _ = env.store.subscribe("7", group, user, "market_user", {"user": name})
        service._market_orders["x"].append((sub, [{"itemId": "x", "platinum": price}]))
    order = {"type": "sell", "visible": True, "id": "order", "itemId": "x", "platinum": 90}
    service._on_market_order(order)
    env.clock[0] = datetime.now(UTC)
    await drain(monkeypatch)
    env.renderer.render.assert_not_awaited()
    order["platinum"] = 40
    service._on_market_order(order)
    env.clock[0] = datetime.now(UTC)
    service._on_market_order(order)
    env.clock[0] = datetime.now(UTC)
    await drain(monkeypatch)
    env.renderer.render.assert_awaited_once()
    notice = env.renderer.render.await_args.args[0].subscription_notice
    assert notice.detail == "物品 · 新卖单价格 40 白金"
    env.ob.send_group_msg.assert_awaited_once()
    env.qq.send_to_group.assert_awaited_once()
    assert mentions(env.ob.send_group_msg.await_args) == ["11", "12"]
    assert mentions(env.qq.send_to_group.await_args) == ["openid"]
    assert env.statuses() == ["sent"] * 4


async def test_full_group_and_shared_text_fallback(env, monkeypatch):
    for n in range(1, 26):
        env.add("100", str(n))
    env.add("qq-channel:abc", "member")
    env.add("101", "")
    env.add("101", "all")
    env.renderer.render.side_effect = RuntimeError("offline")
    await drain(monkeypatch)
    env.renderer.render.assert_awaited_once()
    calls = {c.kwargs["group_id"]: c for c in env.ob.send_group_msg.await_args_list}
    assert env.ob.send_group_msg.await_count == 2
    assert mentions(calls[100]) == [str(n) for n in range(1, 26)]
    assert not mentions(calls[101])
    channel = env.qq.send_to_channel.await_args
    assert mentions(channel) == ["member"]
    assert channel.kwargs["channel_id"] == "abc"
    for call in (*calls.values(), channel):
        assert call.kwargs["message"][-1].type == "text"
        assert "夜灵平野" in str(call.kwargs["message"])
    assert env.statuses() == ["sent"] * 28


async def test_cancel_during_render_and_disable(env, monkeypatch):
    gone = env.add("100", "11")
    env.add("100", "12")
    env.add("qq-group:g", "openid")

    async def render(card):
        assert "已取消" in str(
            await commands.dispatch("unsubscribe", str(gone.number), subscriber=("7", "100", "11"))
        )
        env.store.subscribe("7", "100", "11")
        env.disabled.add("qq-group:g")
        return [b"shared"]

    env.renderer.render.side_effect = render
    await drain(monkeypatch)
    assert mentions(env.ob.send_group_msg.await_args) == ["12"]
    env.qq.send_to_group.assert_not_awaited()
    assert env.statuses() == ["sent", "skipped"]


async def test_slow_group_does_not_block_refill_and_retry(env, monkeypatch):
    monkeypatch.setattr(router, "SEND_SLOTS", 2)
    ready = asyncio.Event()
    for group in ("101", "102", "103", "104"):
        env.add(group, "11")
    env.add("101", "12")
    env.add("101", "11", "later")
    calls = []

    async def send(group_id, message):
        calls.append(group_id)
        if group_id == 101 and calls.count(101) == 1:
            await ready.wait()
            raise TimeoutError
        if group_id == 104:
            ready.set()

    def retry():
        if env.clock[0] != NOW:
            return False
        assert env.statuses() == ["pending", "sent", "sent", "sent", "pending", "pending"]
        env.store.remove_number(1, "7", "101", "12")
        env.clock[0] += timedelta(seconds=5)
        return True

    env.ob.send_group_msg.side_effect = send
    await drain(monkeypatch, retry)
    assert calls == [101, 102, 103, 104, 101, 101]
    assert mentions(env.ob.send_group_msg.await_args_list[4]) == ["11"]
    assert env.renderer.render.await_count == 2  # night reused on retry, then later
    assert env.statuses() == ["sent"] * 5


async def test_lease_and_recovery(env):
    env.add("100", "11")
    env.add("100", "12")
    store = env.store
    online = {("onebot", "7")}
    (old,) = store.claim_groups(NOW, online, set(), 1)
    env.clock[0] += timedelta(seconds=60)
    assert not await router.deliver(env.ob, old[0], group=old)
    store.recover(env.clock[0])
    (new,) = store.claim_groups(env.clock[0], online, set(), 1)
    store.finish_group(old, env.clock[0])
    assert not await router.deliver(env.ob, old[0], group=old)
    env.renderer.render.assert_not_awaited()
    assert await router.deliver(env.ob, new[0], group=new)
    store.finish_group(new, env.clock[0])
    store.recover(env.clock[0])
    assert not store.claim_groups(env.clock[0], online, set(), 1)
    assert env.statuses() == ["sent", "sent"]


async def test_qq_pages_and_private_scope(env, monkeypatch):
    result = await commands.dispatch("subscribe", "夜灵", subscriber=None)
    assert "只支持在 QQ 群" in str(result)
    env.add("qq-group:g", "id1")
    env.add("qq-group:h", "id2")
    env.renderer.render.return_value = [b"page1", b"page2"]
    await drain(monkeypatch)
    env.renderer.render.assert_awaited_once()
    for group, user in (("g", "id1"), ("h", "id2")):
        calls = [
            c for c in env.qq.send_to_group.await_args_list if c.kwargs["group_openid"] == group
        ]
        assert [mentions(c) for c in calls] == [[user], []]
        assert [c.kwargs["message"][-1].data["content"] for c in calls] == [b"page1", b"page2"]


async def test_real_timeout_only_retries_failed_target(env, monkeypatch):
    monkeypatch.setattr(router, "SEND_TIMEOUT", 0.02)
    env.add("100", "11")
    env.add("100", "12")
    env.add("101", "13")

    async def send(group_id, message):
        if group_id == 100:
            await asyncio.Event().wait()

    env.ob.send_group_msg.side_effect = send
    await drain(monkeypatch)
    assert env.statuses() == ["pending", "pending", "sent"]
    assert (
        env.store.db.execute(
            "SELECT last_error FROM subscription_deliveries ORDER BY id"
        ).fetchone()[0]
        == "TimeoutError"
    )
    await env.service.close()
    # Simulate a cold restart, including a different connection to the real database.
    env.service.store = type(env.store)(env.db_path)
    env.service.store.recover(NOW)
    env.clock[0] += timedelta(seconds=5)
    env.ob.send_group_msg.side_effect = None
    await drain(monkeypatch)
    assert [c.kwargs["group_id"] for c in env.ob.send_group_msg.await_args_list] == [100, 101, 100]
    assert mentions(env.ob.send_group_msg.await_args) == ["11", "12"]


async def test_riven_across_filters_uses_public_event_only(env, monkeypatch):
    search = AsyncMock(return_value=Snapshot(data=[], source="fixture"))
    env.service.riven_market = SimpleNamespace(provider=SimpleNamespace(search=search))
    for user, positive, price in [
        ("11", "damage", 200),
        ("12", "critical", 300),
        ("13", "damage", 90),
    ]:
        env.store.subscribe(
            "7",
            "100",
            user,
            "riven",
            {"weapon": "伯斯顿", "slug": "burston", "positives": [positive], "price": price},
        )
    await env.service._tick(NOW)
    search.return_value = Snapshot(
        data=[
            {
                "id": "auction",
                "visible": True,
                "buyout_price": 100,
                "item": {
                    "type": "riven",
                    "weapon_url_name": "burston",
                    "attributes": [
                        {"url_name": "damage", "positive": True},
                        {"url_name": "critical", "positive": True},
                    ],
                },
                "owner": {"ingame_name": "seller"},
            }
        ],
        source="fixture",
    )
    env.clock[0] += timedelta(minutes=10)
    await env.service._tick(env.clock[0])
    await drain(monkeypatch)
    env.ob.send_group_msg.assert_awaited_once()
    assert mentions(env.ob.send_group_msg.await_args) == ["11", "12"]
    env.renderer.render.assert_awaited_once()
    notice = env.renderer.render.await_args.args[0].subscription_notice
    assert notice.detail == "伯斯顿 · 100 白金 · seller"
    assert not notice.riven_positive_filters and notice.riven_negative_filter is None


async def test_identical_group_numbers_on_different_bots(env, monkeypatch):
    env.add("100", "11")
    other = SimpleNamespace(type="OneBot V11", self_id="8", send_group_msg=AsyncMock())
    monkeypatch.setattr(router, "get_bots", lambda: {"7": env.ob, "8": other})
    sub, _ = env.store.subscribe("8", "100", "12")
    env.store.enqueue(sub.id, "night", NOW, NOW)
    await drain(monkeypatch)
    env.renderer.render.assert_awaited_once()
    assert mentions(env.ob.send_group_msg.await_args) == ["11"]
    assert mentions(other.send_group_msg.await_args) == ["12"]


async def test_shutdown_cancels_render_and_leaves_recoverable_claims(env):
    entered = asyncio.Event()
    stopped = asyncio.Event()

    async def render(_):
        entered.set()
        try:
            await asyncio.Event().wait()
        finally:
            stopped.set()

    env.add("100", "11")
    env.add("101", "12")
    env.renderer.render.side_effect = render
    task = asyncio.create_task(router.notifications())
    try:
        await asyncio.wait_for(entered.wait(), 2)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    assert stopped.is_set()
    env.ob.send_group_msg.assert_not_awaited()
    env.store.recover(NOW)
    assert env.statuses() == ["pending", "pending"]
