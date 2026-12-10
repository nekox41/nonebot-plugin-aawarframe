"""Warframe Market public new-order stream and sell-order comparison."""

import asyncio
import json
import logging

from websockets.asyncio.client import connect
from websockets.exceptions import WebSocketException

logger = logging.getLogger(__name__)
URL = "wss://ws.warframe.market/socket"
SUBSCRIBE = "@wfm|cmd/subscribe/newOrders"
NEW_ORDER = "@wfm|event/subscriptions/newOrder"
USER_AGENT = "nonebot-plugin-aawarframe (+https://github.com/nekox41/nonebot-plugin-aawarframe)"


async def new_orders(on_order) -> None:
    delay = 1
    while True:
        try:
            async with connect(URL, subprotocols=["wfm"], user_agent_header=USER_AGENT) as socket:
                await socket.send(
                    json.dumps(
                        {
                            "route": SUBSCRIBE,
                            "id": "new-orders",
                            "payload": {},
                        }
                    )
                )
                async with asyncio.timeout(10):
                    while True:
                        ack = json.loads(await socket.recv())
                        if not isinstance(ack, dict) or ack.get("id") != "new-orders":
                            continue
                        if ack.get("route") != SUBSCRIBE + ":ok":
                            raise ValueError("Market 新订单订阅未获确认")
                        break
                delay = 1
                async for frame in socket:
                    try:
                        message = json.loads(frame)
                    except (ValueError, UnicodeError):
                        continue
                    if isinstance(message, dict) and message.get("route") == NEW_ORDER:
                        order = message.get("payload")
                        if isinstance(order, dict):
                            on_order(order)
        except (OSError, WebSocketException, ValueError):
            logger.warning("Market 新订单连接断开，将重连", exc_info=True)
        await asyncio.sleep(delay)
        delay = min(delay * 2, 60)


def undercut(order: dict, listings: list[dict], rule: dict) -> int | None:
    price = order.get("platinum")
    if order.get("type") != "sell" or not order.get("visible") or type(price) is not int:
        return None
    seller = order.get("user")
    if isinstance(seller, dict):
        slug = seller.get("slug")
        if isinstance(slug, str):
            if slug.casefold() == rule["user"].casefold():
                return None
        elif isinstance(seller.get("ingameName"), str):
            if seller["ingameName"].casefold() == (rule.get("name") or rule["user"]).casefold():
                return None
    if any(own.get("id") == order.get("id") for own in listings):
        return None

    fields = ("itemId", "rank", "subtype", "charges", "amberStars", "cyanStars")
    matching = [
        own["platinum"]
        for own in listings
        if type(own.get("platinum")) is int
        and own["platinum"] > price
        and (own.get("perTrade") or 1) == (order.get("perTrade") or 1)
        and all(own.get(field) == order.get(field) for field in fields)
    ]
    return min(matching, default=None)
