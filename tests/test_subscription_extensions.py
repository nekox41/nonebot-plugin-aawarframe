"""订阅 v2：三类裂缝、S仲裁、目标赏金、阿耶、Market、紫卡和图片提醒。"""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from nonebot_plugin_aawarframe.models.common import Snapshot, SubscriptionKind
from nonebot_plugin_aawarframe.rendering.preview_data import get_preview_card
from nonebot_plugin_aawarframe.rendering.renderer import CardRenderer
from nonebot_plugin_aawarframe.subscriptions.market_feed import undercut
from nonebot_plugin_aawarframe.subscriptions.rules import parse_rule
from nonebot_plugin_aawarframe.subscriptions.service import SubscriptionService
from nonebot_plugin_aawarframe.subscriptions.sources import arbitration_events, fissure_events
from nonebot_plugin_aawarframe.subscriptions.store import Delivery, SubscriptionStore
from nonebot_plugin_aawarframe.subscriptions.targets import (
    aya_events,
    efficient_bounty_events,
    riven_events,
)

UTC = timezone.utc


def _stamp(value):
    return {"$date": {"$numberLong": str(int(value.timestamp() * 1000))}}


def _fissure(node, now, *, hard=False, railjack=False):
    entry = {
        "Node": node,
        "Activation": _stamp(now - timedelta(seconds=10)),
        "Expiry": _stamp(now + timedelta(minutes=50)),
    }
    if railjack:
        entry["ActiveMissionTier"] = "VoidT1"
    else:
        entry["Modifier"] = "VoidT1"
        entry["Hard"] = hard
    return entry


def _order(order_id, item="abc", price=40, *, user="competing"):
    return {
        "id": order_id,
        "type": "sell",
        "itemId": item,
        "platinum": price,
        "quantity": 1,
        "perTrade": 1,
        "visible": True,
        "rank": 0,
        "user": {"status": "ingame", "ingameName": user},
    }


def test_rules_are_normalized_and_bounded():
    assert parse_rule("夜灵").kind == "cetus_night"
    assert parse_rule("地球平原").rule == {"lead_minutes": 15}
    assert parse_rule("裂缝 生存").rule == {
        "mode": "normal",
        "tier": "",
        "planet": "",
        "mission": "生存",
    }
    assert parse_rule("钢铁裂缝 塞德娜").rule["planet"] == "塞德娜"
    assert parse_rule("钢铁裂缝 塞德娜 生存 后纪").rule == {
        "mode": "steel",
        "tier": "后纪",
        "planet": "塞德娜",
        "mission": "生存",
    }
    assert parse_rule("九重天 古纪").rule["mode"] == "railjack"
    assert parse_rule("九重天").kind == "fissure"
    assert parse_rule("仲裁").rule == {}
    assert parse_rule("扎里曼").rule["region"] == "扎里曼"
    assert parse_rule("1999").kind == "bounty"
    assert parse_rule("阿耶").kind == "aya"
    assert parse_rule("wm aa_market_123").rule == {"user": "aa_market_123"}
    assert parse_rule("wmr 伯斯顿 伤害 200").rule["price"] == 200
    for invalid in (
        "夜灵 提前5分钟",
        "仲裁 防御",
        "订阅 仲裁",
        "赏金 地球",
        "wm",
        "wm 伯斯顿 卖价<=50",
        "裂缝 钢铁 古纪",
        "裂缝 古纪 后纪",
        "裂缝 任意",
        "wmr 伯斯顿 伤害 0",
    ):
        with pytest.raises(ValueError):
            parse_rule(invalid)


def test_three_fissure_modes_and_combined_filters(monkeypatch):
    now = datetime(2026, 11, 17, 12, tzinfo=UTC)
    monkeypatch.setattr(
        "nonebot_plugin_aawarframe.subscriptions.sources.node_info",
        lambda node: {"name": node, "missionName": "生存", "systemName": "塞德娜"},
    )
    data = {
        "ActiveMissions": [
            _fissure("normal", now),
            _fissure("steel", now, hard=True),
        ],
        "VoidStorms": [_fissure("railjack", now, railjack=True)],
    }
    for command, expected in (
        ("裂缝 生存", "normal"),
        ("钢铁裂缝 塞德娜 生存 古纪", "steel"),
        ("九重天 古纪 生存 塞德娜", "railjack"),
    ):
        result, _ = fissure_events(data, now, parse_rule(command).rule)
        assert len(result) == 1
        assert expected in result[0].detail
    assert fissure_events(data, now, parse_rule("九重天 防御").rule)[0] == []
    a = fissure_events(data, now, parse_rule("裂缝 生存").rule)[0][0]
    b = fissure_events(data, now, parse_rule("裂缝 生存").rule)[0][0]
    assert a.key == b.key


def test_arbitration_only_s_and_15_minutes():
    now = datetime(2026, 11, 17, 12, tzinfo=UTC)
    start = now + timedelta(minutes=15)
    nodes = {
        "s": {"missionName": "生存", "name": "S节点"},
        "a": {"missionName": "防御", "name": "A节点"},
    }
    schedule = [
        (int(start.timestamp()), "s"),
        (int((start + timedelta(hours=1)).timestamp()), "a"),
    ]
    events, status = arbitration_events(
        schedule,
        nodes,
        now,
        now - timedelta(minutes=1),
        {},
        stats=lambda key: {"grade": "S" if key == "s" else "A"},
    )
    assert len(events) == 1
    assert events[0].due_at == now
    assert events[0].event_at == start
    assert "S 级" in status


def test_quick_bounty_conditions(monkeypatch):
    now = datetime(2026, 11, 17, 12, tzinfo=UTC)
    good = SimpleNamespace(
        index=4,
        mission="歼灭",
        name="简单目标",
        node="测试",
        objectives=["收集3个物品"],
        kind="常规",
    )
    blocked = SimpleNamespace(
        index=5,
        mission="歼灭",
        name="危险目标",
        node="测试",
        objectives=["禁用技能"],
        kind="常规",
    )
    good1999 = SimpleNamespace(
        index=7,
        mission="歼灭",
        name="杀毒任务",
        node="测试",
        objectives=[],
        kind="杀毒",
    )
    vault = SimpleNamespace(
        index=7,
        mission="捕获",
        name="捕获传承种",
        node="测试",
        objectives=["找到保险箱"],
        kind="杀毒",
    )
    monkeypatch.setattr(
        "nonebot_plugin_aawarframe.subscriptions.targets.build_bounties",
        lambda snapshot, now, region: SimpleNamespace(
            bounty_items=[good, blocked] if region != "hex" else [good1999, vault],
            bounty_expiry=now + timedelta(hours=1),
        ),
    )
    snapshot = Snapshot(data={}, source="test")
    for region in ("扎里曼", "圣所"):
        events, status = efficient_bounty_events(snapshot, now, {"region": region})
        assert len(events) == 1
        assert "符合 1 项" in status
    events, _ = efficient_bounty_events(snapshot, now, {"region": "1999"})
    assert len(events) == 2
    assert any("捕获" in event.detail for event in events)


def test_aya_three_tents(monkeypatch):
    now = datetime(2026, 11, 17, 12, tzinfo=UTC)
    monkeypatch.setattr(
        "nonebot_plugin_aawarframe.subscriptions.targets.build_bounties",
        lambda *args, **kwargs: SimpleNamespace(
            bounty_expiry=now + timedelta(minutes=30),
            bounty_locations={
                "帐篷 A": ["搜索并救援", "间谍"],
                "帐篷 B": ["捕获 Grineer 特工"],
                "帐篷 C": ["防御"],
            },
        ),
    )
    events, status = aya_events(Snapshot(data={}, source="test"), now)
    assert len(events) == 1
    assert "帐篷 A" in events[0].detail and "帐篷 B" in events[0].detail
    assert "2 项" in status


def test_market_undercut_requires_same_spec_and_strictly_lower_price():
    own = _order("own", price=50)
    competitor = _order("new", price=40)
    rule = {"user": "alice"}
    assert undercut(competitor, [own], rule) == 50
    for changes in (
        {"type": "buy"},
        {"rank": 10},
        {"subtype": "other"},
        {"perTrade": 2},
        {"platinum": 50},
        {"id": "own"},
        {"user": {"slug": "ALICE"}},
        {"visible": False},
    ):
        assert undercut(competitor | changes, [own], rule) is None


def test_riven_price_is_strict_and_needs_buyout():
    now = datetime(2026, 11, 17, 12, tzinfo=UTC)
    rule = {
        "slug": "burston",
        "weapon": "伯斯顿",
        "positives": ["damage"],
        "negative": None,
        "price": 200,
    }

    def listing(id, cost):
        return {
            "id": id,
            "visible": True,
            "platform": "pc",
            "buyout_price": cost,
            "item": {
                "type": "riven",
                "weapon_url_name": "burston",
                "attributes": [{"url_name": "damage", "positive": True}],
            },
            "owner": {"ingame_name": "Alice"},
        }

    events, _ = riven_events(
        [
            listing("good", 199),
            listing("equal", 200),
            listing("high", 500),
            listing("no-buyout", None),
        ],
        now,
        rule,
    )
    assert len(events) == 1 and events[0].key == "riven-auction:good"


def test_store_transition_dedup_and_rearm(tmp_path):
    from nonebot_plugin_aawarframe.subscriptions.sources import Event

    now = datetime.now(UTC)
    store = SubscriptionStore(tmp_path / "sub.sqlite3")
    sub, _ = store.subscribe("bot", "qq-group:100", "200", "market_user", {"user": "alice"})
    event = Event("market-rank:123", "卖单被压价", "详情", now, now)
    assert store.observe_changes(sub.id, [event], now, notify_initial=True) == 1
    assert store.observe_changes(sub.id, [event], now, notify_initial=True) == 0
    store.close()
    restored = SubscriptionStore(tmp_path / "sub.sqlite3")
    assert restored.observe_changes(sub.id, [event], now, notify_initial=True) == 0
    assert restored.observe_changes(sub.id, [], now, notify_initial=True) == 0
    assert restored.observe_changes(sub.id, [event], now, notify_initial=True) == 1
    restored.close()


@pytest.mark.asyncio
async def test_market_new_orders_use_cached_account_sells_and_deduplicate(tmp_path):
    now = datetime.now(UTC)
    request = AsyncMock(
        return_value=[
            _order("mine", price=50) | {"visible": False, "user": {"platform": "pc"}},
            _order("arcane", item="arcane", price=80) | {"rank": 5},
        ]
    )
    item = SimpleNamespace(id="abc", name=lambda: "川流不息Prime")
    market = SimpleNamespace(
        provider=SimpleNamespace(
            request=request,
            catalog=AsyncMock(return_value=Snapshot(data=[item], source="test")),
        )
    )
    service = SubscriptionService(tmp_path, SimpleNamespace(fetch=AsyncMock()), market=market)
    service.store.subscribe("bot", "qq-group:100", "200", "market_user", {"user": "alice"})
    await service._tick(now)
    order = _order("other", price=40) | {"user": {"slug": "bob", "platform": "switch"}}
    service._on_market_order(order)
    service._on_market_order(order)
    pending = service.store.claim_due(datetime.now(UTC), {"bot"}, protocol="qq")
    assert len(pending) == 1
    assert "川流不息Prime（0 级）" in pending[0].detail
    assert "新卖单价格 40 白金" in pending[0].detail
    assert "alice" not in pending[0].detail and "50 白金" not in pending[0].detail
    await service._tick(now + timedelta(seconds=30))
    request.assert_awaited_once_with("/orders/user/alice")
    await service._tick(now + timedelta(minutes=1))
    assert request.await_count == 2
    await service.close()


@pytest.mark.asyncio
async def test_riven_watcher_baseline_then_new_auction(tmp_path, monkeypatch):
    now = datetime.now(UTC) + timedelta(minutes=1)
    rule = {
        "slug": "burston",
        "weapon": "伯斯顿",
        "positives": ["damage"],
        "negative": None,
        "price": 200,
    }

    def listing(ident):
        return {
            "id": ident,
            "visible": True,
            "platform": "pc",
            "buyout_price": 150,
            "item": {
                "type": "riven",
                "weapon_url_name": "burston",
                "attributes": [{"url_name": "damage", "positive": True}],
            },
            "owner": {"ingame_name": "Seller"},
        }

    rows = [listing("old")]
    provider = SimpleNamespace(
        search=AsyncMock(side_effect=lambda slug, query: Snapshot(data=list(rows), source="test"))
    )
    renderer = SimpleNamespace(render=AsyncMock(return_value=[b"image"]))
    service = SubscriptionService(
        tmp_path,
        SimpleNamespace(fetch=AsyncMock()),
        riven_market=SimpleNamespace(provider=provider),
        renderer=renderer,
    )
    service.store.subscribe("bot", "qq-group:100", "200", "riven", rule)
    await service._tick(now)
    assert service.store.claim_due(now, {"bot"}, protocol="qq") == []
    rows.append(listing("new"))
    before_due = now + timedelta(minutes=9, seconds=59)
    await service._tick(before_due)
    assert provider.search.await_count == 1
    assert service.store.claim_due(before_due, {"bot"}, protocol="qq") == []
    later = now + timedelta(minutes=10)
    await service._tick(later)
    assert provider.search.await_count == 2
    deliveries = service.store.claim_due(later, {"bot"}, protocol="qq")
    assert len(deliveries) == 1
    assert deliveries[0].rule["positives"] == ["damage"]
    message = await service.prepare_delivery(deliveries[0], later)
    assert any(segment.type == "image" for segment in message)
    await service.close()


@pytest.mark.parametrize(
    ("negative", "label"),
    [("has", "任意负面词条"), ("zoom", "变焦"), ("unknown_stat", "unknown_stat")],
)
async def test_riven_notice_includes_subscribed_filters(tmp_path, monkeypatch, negative, label):
    monkeypatch.setattr(
        "nonebot_plugin_aawarframe.subscriptions.service.attributes",
        lambda: {"damage": {"name": "伤害"}, "zoom": {"name": "变焦"}},
    )
    service = SubscriptionService(tmp_path, SimpleNamespace())
    renderer = CardRenderer()
    now = datetime.now(UTC)
    delivery = Delivery(
        id=1,
        subscription_id=1,
        bot_id="bot",
        group_id="100",
        user_id="200",
        event_at=now,
        attempts=1,
        kind="riven",
        title="发现低价紫卡",
        detail="伯斯顿 · 150 白金 · TennoSeller",
        rule={"positives": ["damage"], "negative": negative},
    )
    try:
        html = renderer.html(service._notification_card(delivery, now))
        assert 'filter-positive">伤害</span>' in html
        assert f'filter-negative">{label}</span>' in html
        message = await service.prepare_delivery(delivery, now)
        assert "订阅正面词条：伤害" in message[1].data["text"]
        assert f"订阅负面词条：{label}" in message[1].data["text"]
    finally:
        await renderer.close()
        await service.close()


def test_subscription_card_renders_with_notification_header():
    from nonebot_plugin_aawarframe.models.common import Card, Section
    from nonebot_plugin_aawarframe.rendering.renderer import CardRenderer

    renderer = CardRenderer()
    card = Card(
        title="发现新虚空裂缝",
        source="AAWarframe · 订阅提醒",
        sections=[Section(title="本次触发", rows=[["古纪生存", "虚空"]])],
    )
    rendered = renderer.html(card)
    assert 'class="claude-group subscription-event"' in rendered
    assert "<h1>发现新虚空裂缝</h1>" in rendered
    assert "古纪生存" in rendered


@pytest.mark.parametrize("kind", list(SubscriptionKind))
async def test_subscription_delivery_shows_only_the_triggered_event(tmp_path, kind):
    service = SubscriptionService(tmp_path, SimpleNamespace())
    preview = get_preview_card(f"subscription_{kind.value}")
    notice = preview.subscription_notice
    now = notice.event_at - timedelta(minutes=14, seconds=37)
    try:
        unrelated, _ = service.store.subscribe(
            "bot",
            "100",
            "200",
            "market_user",
            {"user": "hidden", "name": "OtherMarketSeller"},
        )
        service.store.set_status(unrelated.id, "OtherSubscriptionStatus")
        detail = notice.detail
        if kind == SubscriptionKind.ARBITRATION:
            detail = detail.replace("11-21 02:00", "北京时间 11-21 02:00")
        delivery = Delivery(
            id=1,
            subscription_id=999,
            bot_id="bot",
            group_id="100",
            user_id="200",
            event_at=notice.event_at,
            attempts=1,
            kind=kind.value,
            title=preview.title,
            detail=detail,
        )
        renderer = CardRenderer()
        card = service._notification_card(delivery, now)
        try:
            assert renderer._template_name(card) == f"subscription_{kind.value}/claude.html"
            html = renderer.html(card)
        finally:
            await renderer.close()
        assert f"<h1>{preview.title}</h1>" in html
        assert html.count('<section class="subscription-detail">') == 1
        if kind == SubscriptionKind.CETUS_NIGHT:
            assert "还有 14 分 37 秒进入黑夜" in html
        elif kind == SubscriptionKind.AYA:
            assert "帐篷 A" in html and "解放营地" in html
        else:
            assert notice.detail.split(" · ", 1)[0] in html
        if kind in {SubscriptionKind.FISSURE, SubscriptionKind.ARBITRATION}:
            assert '<dl class="subscription-task">' in html
            assert "<dt>任务类型</dt>" in html and "<dt>地点</dt>" in html
            assert '<span class="subscription-tag">' in html
            assert '<p class="subscription-schedule">' in html

        message = await service.prepare_delivery(delivery, now)
        assert [segment.type for segment in message] == ["at", "text"]
        text = message[1].data["text"]
        assert preview.title in text and notice.detail in text
        for fragment in ("北京时间", "其他订阅", "OtherMarketSeller", "OtherSubscriptionStatus"):
            assert fragment not in html and fragment not in text
    finally:
        await service.close()
