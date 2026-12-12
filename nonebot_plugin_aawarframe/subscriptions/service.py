"""QQ 群订阅：单一调度器、去重事件与图片提醒。"""

import asyncio
import logging
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from math import ceil
from pathlib import Path
from urllib.parse import quote

from ..commands.parsing import parse_riven_market
from ..localization.riven_attributes import allowed, attributes
from ..localization.rivens import resolve_riven_weapon
from ..models.common import Card, Section, SubscriptionKind, SubscriptionNotice
from ..models.errors import UserInputError
from ..models.riven_market import RivenMarketQuery
from ..protocols.message import Message, MessageSegment
from ..providers.worldstate import WorldStateProvider
from ..rendering.viewmodels import fallback_text
from ..worldstate.parsers.cycles import cetus_cycle
from .market_feed import new_orders, undercut
from .rules import (
    next_cetus_occurrence,
    parse_rule,
)
from .sources import arbitration_events, fissure_events
from .store import Delivery, Subscription, SubscriptionStore
from .targets import aya_events, efficient_bounty_events, riven_events

logger = logging.getLogger(__name__)
UTC = timezone.utc
BEIJING = timezone(timedelta(hours=8))
MARKET_INTERVAL = timedelta(minutes=1)
RIVEN_INTERVAL = timedelta(minutes=10)


class SubscriptionService:
    def __init__(
        self,
        cache_dir: Path,
        provider: WorldStateProvider,
        *,
        arbitration=None,
        market=None,
        riven_market=None,
        renderer=None,
    ):
        self.provider = provider
        self.arbitration = arbitration
        self.market = market
        self.riven_market = riven_market
        self.renderer = renderer
        self.store = SubscriptionStore(cache_dir / "subscriptions.sqlite3")
        self.task: asyncio.Task[None] | None = None
        self.market_task: asyncio.Task[None] | None = None
        self._market_orders: dict[str, list[tuple[Subscription, list[dict]]]] = {}
        self._market_baselines: dict[str, tuple[datetime, list[dict]]] = {}
        self._market_labels: dict[str, str] = {}
        self._market_checked: dict[tuple, datetime] = {}

    async def handle(self, feature: str, arguments: str, scope: tuple[str, str, str] | None) -> str:
        if scope is None:
            raise UserInputError("订阅提醒暂时只支持在 QQ 群中使用。")
        bot_id, group_id, user_id = scope
        if feature == "subscribe":
            try:
                spec = parse_rule(arguments)
                rule = spec.rule
                if spec.kind == "market_user":
                    if self.market is None:
                        raise ValueError("Market 数据源暂不可用。")
                    user = rule["user"]
                    endpoint = (
                        "userId"
                        if (len(user) == 24 and all(c in "0123456789abcdef" for c in user.lower()))
                        else "user"
                    )
                    profile = await self.market.provider.request(
                        "/" + endpoint + "/" + quote(user, safe="")
                    )
                    if not isinstance(profile, dict) or not profile.get("slug"):
                        raise ValueError("未找到此 Warframe Market 用户。")
                    rule = {
                        "user": profile["slug"],
                        "name": profile.get("ingameName", profile["slug"]),
                    }
                if spec.kind == "riven":
                    if self.riven_market is None:
                        raise ValueError("紫卡 Market 数据源暂不可用。")
                    query = parse_riven_market(rule["query"])
                    if not query.positives and query.negative is None:
                        raise ValueError("紫卡订阅必须指定至少一个词条。")
                    weapon = resolve_riven_weapon(query.weapon)
                    kind = weapon.metadata.get("weapon_type") or weapon.metadata.get("rivenType")
                    catalog = attributes()
                    for slug in query.positives:
                        if not allowed(catalog[slug], kind, True):
                            raise ValueError("该武器不支持正面词条：" + slug)
                    if query.negative not in {None, "has"} and not allowed(
                        catalog[query.negative], kind, False
                    ):
                        raise ValueError("该武器不支持负面词条：" + query.negative)
                    rule = {
                        "weapon": weapon.name(),
                        "slug": weapon.metadata.get("slug") or weapon.id,
                        "positives": sorted(query.positives),
                        "negative": query.negative,
                        "price": rule["price"],
                    }
                subscription, created = self.store.subscribe(
                    bot_id, group_id, user_id, spec.kind, rule
                )
            except UserInputError:
                raise
            except ValueError as exc:
                raise UserInputError(str(exc)) from exc
            prefix = "订阅成功" if created else "该订阅已存在"
            message = f"{prefix}（编号 {subscription.number}）：{subscription.label}。"
            if spec.kind == "cetus_night":
                try:
                    snapshot = await self.provider.fetch()
                    if not snapshot.stale:
                        now = datetime.now(UTC)
                        cycle, _ = cetus_cycle(snapshot.data, now)
                        occurrence = next_cetus_occurrence(cycle, now, subscription.created_at)
                        message += (
                            f"\n预计下次提醒：{occurrence.due_at.astimezone(BEIJING):%m-%d %H:%M}。"
                        )
                except Exception:
                    logger.warning("夜灵订阅保存成功，但无法计算提醒时间", exc_info=True)
                    message += "\n暂时无法取得最新周期，后台会自动重试。"
            elif spec.kind == "arbitration":
                message += "\n所有 S 级仲裁将在开始前固定 15 分钟提醒。"
            elif spec.kind == "market_user":
                message += "\n出现同规格且价格更低的新卖单时提醒。"
            elif spec.kind == "riven":
                message += "\n每 10 分钟查询一次紫卡市场，首次检查建立基线。之后发现符合条件的新挂单时提醒。"
            else:
                message += "\n首次检查建立基线；之后发现新的符合条件事件才提醒。"
            return message
        if feature == "list_subscriptions":
            if arguments.strip():
                raise UserInputError("用法：我的订阅")
            subscriptions = self.store.list_for(bot_id, group_id, user_id)
            if not subscriptions:
                return "你在本群暂无订阅。"
            rows = self._grid_rows(subscriptions)
            return "\n".join(
                ["你在本群的订阅："]
                + ["  |  ".join(row) for row in rows]
                + ["取消方式：取消订阅 <编号>"]
            )
        if feature == "unsubscribe":
            if not arguments.strip().isascii() or not arguments.strip().isdecimal():
                raise UserInputError("用法：取消订阅 <编号>")
            number = int(arguments.strip())
            if number <= 0 or not self.store.remove_number(number, bot_id, group_id, user_id):
                raise UserInputError("未找到你在本群的该订阅。")
            return f"已取消订阅 #{number}。"
        raise UserInputError("未知订阅命令。")

    @staticmethod
    def _grid_rows(subscriptions: list[Subscription]) -> list[list[str]]:
        """按编号升序，三列紧凑排列，每项只显示编号和订阅名称。"""
        cells = [f"#{sub.number} {sub.label}" for sub in subscriptions]
        return [
            cells[index : index + 3] + [""] * (3 - len(cells[index : index + 3]))
            for index in range(0, len(cells), 3)
        ]

    def list_card(self, scope: tuple[str, str, str] | None) -> Card | None:
        """供消息路由渲染；内部 ID 和运行状态都不展示。"""
        if scope is None:
            raise UserInputError("订阅提醒暂时只支持在 QQ 群中使用。")
        subscriptions = self.store.list_for(*scope)
        if not subscriptions:
            return None
        return Card(
            title="我的订阅",
            source="AAWarframe · 订阅清单",
            sections=[
                Section(
                    title=f"当前订阅 · {len(subscriptions)} 项",
                    columns=["订阅", "订阅", "订阅"],
                    rows=self._grid_rows(subscriptions),
                )
            ],
        )

    def start(self) -> None:
        if self.task is None or self.task.done():
            self.store.recover(datetime.now(UTC))
            self.task = asyncio.create_task(self._run(), name="aawarframe-subscriptions")

    async def _run(self) -> None:
        while True:
            try:
                await self._tick()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("订阅检查失败，将在下一轮重试")
            await asyncio.sleep(15)

    async def _world_tick(self, subscriptions: list[Subscription], now: datetime) -> None:
        relevant = [
            s for s in subscriptions if s.kind in {"cetus_night", "fissure", "bounty", "aya"}
        ]
        if not relevant:
            return
        try:
            snapshot = await self.provider.fetch()
            if snapshot.stale:
                raise ValueError("官方世界状态仍是过期缓存")
        except Exception:
            logger.warning("世界状态获取失败，跳过本轮订阅事件", exc_info=True)
            for sub in relevant:
                self.store.set_status(sub.id, "世界状态暂不可用")
            return
        for sub in relevant:
            try:
                if sub.kind == "cetus_night":
                    cycle, _ = cetus_cycle(snapshot.data, now)
                    occurrence = next_cetus_occurrence(cycle, now, sub.created_at)
                    self.store.enqueue(
                        sub.id,
                        occurrence.key,
                        occurrence.due_at,
                        occurrence.event_at,
                    )
                    self.store.set_status(
                        sub.id,
                        f"目前{cycle.state} · 下次黑夜 "
                        f"{occurrence.event_at.astimezone(BEIJING):%m-%d %H:%M}",
                    )
                else:
                    if sub.kind == "fissure":
                        events, status = fissure_events(snapshot.data, now, sub.rule)
                    elif sub.kind == "bounty":
                        if sub.rule.get("region") not in {"扎里曼", "圣所", "1999"}:
                            self.store.set_status(sub.id, "旧版赏金规则已停用，请取消并重订")
                            continue
                        events, status = efficient_bounty_events(snapshot, now, sub.rule)
                    else:
                        events, status = aya_events(snapshot, now)
                    self.store.observe(sub.id, events, now)
                    self.store.set_status(sub.id, status)
            except Exception:
                logger.exception("订阅 #%s 世界状态解析失败", sub.id)
                self.store.set_status(sub.id, "数据解析暂不可用")

    def _arbitration_tick(self, subscriptions: list[Subscription], now: datetime) -> None:
        if not self.arbitration:
            return
        for sub in subscriptions:
            if sub.kind != "arbitration":
                continue
            try:
                events, status = arbitration_events(
                    self.arbitration.schedule,
                    self.arbitration.nodes,
                    now,
                    sub.created_at,
                    sub.rule,
                    stats=self.arbitration.stats_for,
                )
                for event in events:
                    self.store.enqueue(
                        sub.id,
                        event.key,
                        event.due_at,
                        event.event_at,
                        event.title,
                        event.detail,
                    )
                self.store.set_status(sub.id, status)
            except Exception:
                logger.exception("仲裁排期匹配失败：订阅 #%s", sub.id)
                self.store.set_status(sub.id, "仲裁排期暂不可用")

    async def _sync_market_orders(self, subscriptions: list[Subscription], now: datetime) -> None:
        grouped: dict[str, list[Subscription]] = {}
        for sub in subscriptions:
            if sub.kind == "market_user":
                grouped.setdefault(sub.rule["user"], []).append(sub)
            elif sub.kind == "market":
                self.store.set_status(sub.id, "旧版规则已停用，请取消后使用：订阅 wm 用户ID")
        for user in list(self._market_baselines):
            if user not in grouped:
                del self._market_baselines[user]
        if not grouped or self.market is None:
            self._market_orders.clear()
            if self.market_task is not None:
                self.market_task.cancel()
                await asyncio.gather(self.market_task, return_exceptions=True)
                self.market_task = None
            return
        for user, group in grouped.items():
            cached = self._market_baselines.get(user)
            if cached and now - cached[0] < MARKET_INTERVAL:
                continue
            try:
                orders = await self.market.provider.request("/orders/user/" + quote(user, safe=""))
                if not isinstance(orders, list):
                    raise ValueError("Market 用户订单数据结构异常")
                sells = [o for o in orders if isinstance(o, dict) and o.get("type") == "sell"]
                self._market_baselines[user] = (now, sells)
                for sub in group:
                    self.store.set_status(sub.id, f"监控 {len(sells)} 个卖单")
            except Exception:
                self._market_baselines.pop(user, None)
                logger.warning("Market 卖单同步失败：%s", user, exc_info=True)
                for sub in group:
                    self.store.set_status(sub.id, "Market 卖单暂不可用")

        index: dict[str, list[tuple[Subscription, list[dict]]]] = {}
        for user, (_, orders) in self._market_baselines.items():
            by_item: dict[str, list[dict]] = {}
            for order in orders:
                item_id = order.get("itemId")
                if isinstance(item_id, str):
                    by_item.setdefault(item_id, []).append(order)
            for item_id, listings in by_item.items():
                index.setdefault(item_id, []).extend((sub, listings) for sub in grouped[user])
        self._market_orders = index
        if index:
            try:
                catalog = await self.market.provider.catalog()
                self._market_labels = {i.id: i.name() for i in catalog.data if i.id in index}
            except Exception:
                logger.debug("Market 物品名称映射不可用", exc_info=True)
        if self.task is not None and (self.market_task is None or self.market_task.done()):
            self.market_task = asyncio.create_task(new_orders(self._on_market_order))

    def _on_market_order(self, order: dict) -> None:
        item_id = order.get("itemId")
        order_id = order.get("id")
        if not isinstance(item_id, str) or not isinstance(order_id, str) or not order_id:
            return
        now = datetime.now(UTC)
        for sub, listings in self._market_orders.get(item_id, ()):
            price = undercut(order, listings, sub.rule)
            if price is None:
                continue
            label = self._market_labels.get(item_id, item_id)
            if isinstance(order.get("rank"), int):
                label += f"（{order['rank']} 级）"
            # 只保存公开卖单信息，不把被监控账号及其报价发给其他订阅人。
            detail = f"{label} · 新卖单价格 {order['platinum']} 白金"
            self.store.enqueue(
                sub.id, "market-new-order:" + order_id, now, now, "出现更低价的新卖单", detail
            )

    async def _market_tick(self, subscriptions: list[Subscription], now: datetime) -> None:
        await self._sync_market_orders(subscriptions, now)
        if self.riven_market is None:
            return
        rivens: dict[tuple, list[Subscription]] = {}
        for sub in subscriptions:
            if sub.kind != "riven":
                continue
            rule = sub.rule
            key = (rule["slug"], tuple(rule["positives"]), rule.get("negative"))
            rivens.setdefault(key, []).append(sub)
        # 同一拍卖可命中多个独立查询。等这一轮查询齐备再同步入队，避免分批提醒。
        matches = []
        for key, group in rivens.items():
            clock = ("riven", *key)
            if now - self._market_checked.get(clock, now - RIVEN_INTERVAL) < RIVEN_INTERVAL:
                continue
            self._market_checked[clock] = now
            slug, positives, negative = key
            query = RivenMarketQuery(weapon=slug, positives=list(positives), negative=negative)
            try:
                snapshot = await self.riven_market.provider.search(slug, query)
                if snapshot.stale:
                    raise ValueError("Market 紫卡搜索为过期缓存")
                for sub in group:
                    events, status = riven_events(snapshot.data, now, sub.rule)
                    matches.append((sub.id, events, status))
            except Exception:
                logger.warning("紫卡条件订阅失败：%s", key, exc_info=True)
                for sub in group:
                    self.store.set_status(sub.id, "紫卡市场暂不可用")

        for sub_id, events, status in matches:
            self.store.observe(sub_id, events, now)
            self.store.set_status(sub_id, status)

    def _notification_card(self, delivery: Delivery, now: datetime) -> Card:
        title = delivery.title or "订阅提醒"
        # Events already in the outbox may still carry the old timezone wording.
        detail = delivery.detail.replace("北京时间 ", "").replace("北京时间", "")
        if delivery.kind == SubscriptionKind.CETUS_NIGHT:
            title = "夜灵平野"
            remaining = max(0, ceil((delivery.event_at - now).total_seconds()))
            minutes, seconds = divmod(remaining, 60)
            detail = f"还有 {minutes} 分 {seconds} 秒进入黑夜"
        card = Card(
            title=title,
            source="AAWarframe · 订阅提醒",
            fetched_at=now,
            page_number=1,
            total_pages=1,
        )
        try:
            kind = SubscriptionKind(delivery.kind)
        except ValueError:
            # Pending rows from retired rules can still carry a valid event.
            if detail:
                card.sections = [Section(title="本次触发", rows=[[detail]])]
        else:
            card.subscription_notice = SubscriptionNotice(
                kind=kind, detail=detail, event_at=delivery.event_at
            )
            if kind == SubscriptionKind.RIVEN:
                positives = delivery.rule.get("positives") or []
                negative = delivery.rule.get("negative")
                if positives or negative:
                    try:
                        catalog = attributes()
                    except (OSError, ValueError):
                        catalog = {}
                    card.subscription_notice.riven_positive_filters = [
                        catalog.get(slug, {}).get("name", slug) for slug in positives
                    ]
                    if negative:
                        card.subscription_notice.riven_negative_filter = (
                            "任意负面词条"
                            if negative == "has"
                            else catalog.get(negative, {}).get("name", negative)
                        )
        return card

    async def event_body(self, delivery: Delivery, now: datetime) -> Message:
        """群发正文仅包含事件信息。旧版 Market 队列可能存有个人监控账号。"""
        if delivery.kind == "market_user" and " · 新卖单价格 " not in delivery.detail:
            delivery = replace(delivery, detail="出现更低价的新卖单，请查看 Market。")
        return await self._render_body(replace(delivery, rule={}), now)

    async def _render_body(self, delivery: Delivery, now: datetime) -> Message:
        card = self._notification_card(delivery, now)
        if self.renderer is not None:
            try:
                async with asyncio.timeout(25):
                    images = await self.renderer.render(card)
                if not images:
                    raise ValueError("卡片渲染结果为空")
                return Message(MessageSegment.image(image) for image in images)
            except Exception:
                logger.exception("订阅图片生成失败，回退文本")
        return Message(MessageSegment.text("\n" + fallback_text(card)))

    async def prepare_delivery(self, delivery: Delivery, now: datetime) -> Message:
        """兼容单条领取的内部 API。群发由路由在临发送时添加提及。"""
        message = Message(MessageSegment.at(delivery.user_id))
        message += await self._render_body(delivery, now)
        return message

    async def _tick(self, now: datetime | None = None) -> None:
        now = now or datetime.now(UTC)
        subscriptions = self.store.all_active()
        if not subscriptions:
            await self._sync_market_orders([], now)
            return
        self._arbitration_tick(subscriptions, now)
        await self._world_tick(subscriptions, now)
        await self._market_tick(subscriptions, now)
        self.store.expire(now)

    async def close(self) -> None:
        if self.task is not None:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
            self.task = None
        if self.market_task is not None:
            self.market_task.cancel()
            await asyncio.gather(self.market_task, return_exceptions=True)
            self.market_task = None
        self.store.close()
