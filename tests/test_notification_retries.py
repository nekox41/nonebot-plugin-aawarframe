"""Notification retry count and exponential backoff regressions."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from nonebot_plugin_aawarframe import router
from nonebot_plugin_aawarframe.commands import router as commands
from nonebot_plugin_aawarframe.subscriptions.service import SubscriptionService
from nonebot_plugin_aawarframe.subscriptions.sources import Event
from nonebot_plugin_aawarframe.subscriptions.store import SubscriptionStore

UTC = timezone.utc


@pytest.mark.asyncio
async def test_notification_failure_uses_attempt_count_claimed_by_store(monkeypatch):
    bot = SimpleNamespace(type="OneBot V11", self_id="bot")
    item = SimpleNamespace(id=12, attempts=1, bot_id="bot", group_id="100")
    store = SimpleNamespace(
        claim_due=Mock(
            side_effect=lambda now, ids, protocol=None: [item] if protocol == "onebot" else []
        ),
        mark_failed=Mock(),
        mark_sent=Mock(),
    )
    runtime = SimpleNamespace(subscriptions=SimpleNamespace(store=store))
    monkeypatch.setattr(router, "get_bots", lambda: {"bot": bot})
    monkeypatch.setattr(router, "get_runtime", lambda: runtime)
    monkeypatch.setattr(router, "deliver", AsyncMock(side_effect=RuntimeError("send failed")))

    class StopLoop(Exception):
        pass

    async def stop_sleep(_seconds):
        raise StopLoop

    monkeypatch.setattr(router.asyncio, "sleep", stop_sleep)

    with pytest.raises(StopLoop):
        await router.notifications()

    args = store.mark_failed.call_args.args
    assert args[0] == item.id
    assert args[1] == item.attempts
    assert args[3] == "RuntimeError"


def test_delivery_retries_exactly_five_claimed_attempts(tmp_path):
    store = SubscriptionStore(tmp_path / "subscriptions.sqlite3")
    now = datetime(2026, 12, 8, tzinfo=UTC)
    sub, _ = store.subscribe("bot", "100", "200", "market_user", {"user": "alice"})
    event = Event("market-rank:test", "被压价", "详情", now, now)
    assert store.observe_changes(sub.id, [event], now, notify_initial=True) == 1

    for attempt in range(1, 6):
        claimed = store.claim_due(now, {"bot"}, protocol="onebot")
        assert len(claimed) == 1
        delivery = claimed[0]
        assert delivery.attempts == attempt

        store.mark_failed(delivery.id, delivery.attempts, now, "RuntimeError")
        row = store.db.execute(
            "SELECT status,attempts,next_attempt_at FROM subscription_deliveries WHERE id=?",
            (delivery.id,),
        ).fetchone()
        assert row["attempts"] == attempt
        if attempt < 5:
            assert row["status"] == "pending"
            delay = 5 * 2 ** (attempt - 1)
            assert row["next_attempt_at"] == pytest.approx(now.timestamp() + delay)
            now += timedelta(seconds=delay)
        else:
            assert row["status"] == "failed"

    assert store.claim_due(now + timedelta(days=1), {"bot"}, protocol="onebot") == []
    store.close()


@pytest.mark.parametrize(
    ("adapter", "group", "method"),
    [
        ("OneBot V11", "100", "send_group_msg"),
        ("QQ", "qq-group:100", "send_to_group"),
        ("QQ", "qq-channel:100", "send_to_channel"),
    ],
)
@pytest.mark.parametrize("when", ["before_render", "during_render", "resubscribe"])
async def test_cancel_claimed_notification(tmp_path, monkeypatch, adapter, group, method, when):
    send = AsyncMock()
    bot = SimpleNamespace(type=adapter, self_id="bot", **{method: send})
    scope = ("bot", group, "200")
    service = SubscriptionService(tmp_path, provider=None)
    runtime = SimpleNamespace(
        subscriptions=service, control=SimpleNamespace(group_enabled=lambda *_: True)
    )
    monkeypatch.setattr(router, "get_runtime", lambda: runtime)
    monkeypatch.setattr(commands, "get_runtime", lambda: runtime)
    store = service.store
    now = datetime(2026, 12, 8, tzinfo=UTC)

    def claim(subscription):
        store.enqueue(subscription.id, "event", now, now)
        (item,) = store.claim_due(now, {"bot"}, protocol=router.protocol(bot))
        return item

    async def cancel():
        return await commands.dispatch("unsubscribe", str(sub.number), subscriber=scope)

    async def render(_card):
        if when != "before_render":
            await cancel()
            if when == "resubscribe":
                store.subscribe(*scope)
        return [b"image"]

    try:
        sub, _ = store.subscribe(*scope)
        item = claim(sub)
        service.renderer = SimpleNamespace(render=AsyncMock(side_effect=render))
        if when == "before_render":
            await cancel()
        await router.deliver(bot, item)
        assert not store.has_subscription(sub.id)
        send.assert_not_awaited()
        assert service.renderer.render.await_count == (when != "before_render")

        if when == "resubscribe":
            (replacement,) = store.list_for(*scope)
            assert replacement.number == sub.number and replacement.id != sub.id
            service.renderer = SimpleNamespace(render=AsyncMock(return_value=[b"image"]))
            await router.deliver(bot, claim(replacement))
            send.assert_awaited_once()
    finally:
        await service.close()
