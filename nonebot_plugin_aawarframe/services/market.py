# Desc: 共用市场物品、等级匹配并整理 Top 买卖订单。
# Date: 2026-11-14
# Author: Aameow

import asyncio
import re
from html import unescape
from time import monotonic

from ..localization.resolver import ItemResolver
from ..models.common import Card, DataStatus
from ..models.errors import UserInputError
from ..models.market import MarketBoard, MarketQuery, Order
from ..providers.market import MarketProvider


class MarketService:
    def __init__(self, provider: MarketProvider):
        self.provider = provider
        self._resolver_lock = asyncio.Lock()
        self._state = None

    async def _catalog_resolver(self):
        async with self._resolver_lock:
            now = monotonic()
            if self._state:
                deadline, revision, marker, resolver = self._state
                if now < deadline and resolver.grq.version == revision:
                    return marker, resolver
            catalog = await self.provider.catalog()
            resolver = await asyncio.to_thread(ItemResolver, catalog.data)
            # Keep the public catalogue's age/source, not another deep copy of every product.
            marker = catalog.model_copy(update={"data": None})
            self._state = (
                now + (60 if catalog.stale else 3600),
                resolver.grq.version,
                marker,
                resolver,
            )
            return marker, resolver

    async def resolve_item(self, query: MarketQuery):
        catalog, resolver = await self._catalog_resolver()
        result = resolver.resolve_result(query.name)
        if result.status == "ambiguous":
            raise UserInputError(
                "名称不够明确，请使用完整名称："
                + "、".join(
                    f"{e.name()}（{e.identifiers.get('market.slug', e.id)}）"
                    for e in result.candidates
                )
            )
        slug = result.resource.identifiers.get("market.slug") if result.resource else None
        if slug is None:
            raise UserInputError("未找到匹配物品，请使用更完整的中文或英文名称。")
        details = await self.provider.item(slug)
        item = details.data
        if not item.tradable:
            raise UserInputError("此物品不可交易。")
        if query.max_rank and item.max_rank is None:
            raise UserInputError("此物品不存在等级。")
        rank = item.max_rank if query.max_rank else query.rank
        if rank is not None and (item.max_rank is None or rank > item.max_rank):
            raise UserInputError("等级超出此物品范围。")
        if rank is None and item.max_rank is not None:
            rank = 0
        if query.subtype is not None and query.subtype not in item.subtypes:
            raise UserInputError("不支持此子类型，可用值：" + "、".join(item.subtypes))
        return catalog, details, query.model_copy(update={"rank": rank})

    async def query(self, query: MarketQuery) -> Card:
        catalog, details, effective = await self.resolve_item(query)
        item = details.data
        rank = effective.rank
        slug = item.slug
        snapshot = await self.provider.orders(slug, effective)
        board = MarketBoard(
            name=item.name(),
            rank=rank,
            max_rank=item.max_rank,
            subtype=query.subtype,
        )
        localized = item.i18n.get("zh-hans") or item.i18n.get("en")
        board.description = plain_description(localized.description if localized else "")
        board.image = await self.provider.icon(item)
        # Top 接口已按交易规则排序；本地只校验条件和截取条数。
        for side, limit in [("sell", 5), ("buy", 3)]:
            orders = [
                o
                for o in getattr(snapshot.data, side)
                if o.type == side and self.visible(o, effective)
            ]
            setattr(board, side, orders[:limit])
        return Card(
            title=item.name(),
            market_board=board,
            source=snapshot.source,
            fetched_at=snapshot.fetched_at,
            stale=snapshot.stale or details.stale or catalog.stale,
            status=DataStatus.OK if board.sell or board.buy else DataStatus.EMPTY,
        )

    @staticmethod
    def visible(order: Order, query: MarketQuery) -> bool:
        return bool(
            order.visible
            and order.user
            and order.user.status in {"online", "ingame"}
            and order.quantity >= order.per_trade
            and (
                order.user.platform == query.platform or (query.crossplay and order.user.crossplay)
            )
            and (query.rank is None or order.rank == query.rank)
            and (query.subtype is None or order.subtype == query.subtype)
        )


def plain_description(value: str) -> str:
    value = re.sub(r"(?i)<br\s*/?>|</p>", "\n", value)
    value = unescape(re.sub(r"<[^>]+>", "", value))
    return "\n".join(line.strip() for line in value.splitlines() if line.strip())
