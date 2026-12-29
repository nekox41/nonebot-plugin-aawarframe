"""Opt-in native QQ buttons; commands work independently of platform privileges."""

import logging
import re
import secrets
import time
from dataclasses import dataclass
from typing import Literal

from ..commands.parsing import parse_riven_ranking
from ..models.errors import UserInputError
from ..subscriptions.rules import (
    FISSURE_FEATURES,
    MISSIONS,
    PLANETS,
    TIERS,
    describe,
    fissure_arguments,
    fissure_rule_for_feature,
    parse_rule,
)
from .message import Message, MessageSegment

logger = logging.getLogger(__name__)
PREFIX = "aawf1_"
TTL = 300
MAX_ACTIONS = 4096
ActionKind = Literal["query", "picker", "preview", "subscribe", "cancel_preview", "cancel"]
Scope = tuple[str, str, str | None, str]


@dataclass(frozen=True)
class Action:
    scope: Scope  # app id, bot id, scoped group (None=C2C), actor
    kind: ActionKind
    feature: str
    arguments: str
    expires: float
    subscription_id: int | None = None


class ActionStore:
    """Bounded, process-local capability store. Restart invalidates old buttons."""

    def __init__(self, *, clock=time.monotonic):
        self.clock = clock
        self.actions: dict[str, Action] = {}
        self.events: dict[tuple[str, str], float] = {}

    def _prune(self):
        now = self.clock()
        self.actions = {k: v for k, v in self.actions.items() if v.expires > now}
        self.events = {k: v for k, v in self.events.items() if v > now}

    def issue(self, scope, kind, feature, arguments="", subscription_id=None):
        self._prune()
        if len(self.actions) >= MAX_ACTIONS:
            self.actions.pop(next(iter(self.actions)))
        token = PREFIX + secrets.token_urlsafe(18)
        self.actions[token] = Action(
            scope, kind, feature, arguments, self.clock() + TTL, subscription_id
        )
        return token

    def claim_event(self, app, event_id):
        self._prune()
        key = (app, event_id)
        if not event_id or key in self.events:
            return False
        if len(self.events) >= MAX_ACTIONS:
            return False
        self.events[key] = self.clock() + TTL
        return True

    def take(self, token, scope):
        """Check actor before consuming; a forwarded group message cannot steal a button."""
        self._prune()
        action = self.actions.get(token)
        if action is None or action.scope != scope:
            return None
        return self.actions.pop(token)


actions = ActionStore()


def enabled(runtime):
    return bool(getattr(runtime.config, "aawarframe_qq_native_keyboard", False))


def allowed(runtime, scope: Scope, feature):
    _, bot, group, user = scope
    return (
        group is None or runtime.control.group_enabled(bot, group)
    ) and runtime.control.permits_feature(feature, user, group)


def _supported(scope):
    app, bot, group, user = scope
    return bool(app and bot and user and (group is None or group.startswith("qq-group:")))


def _keyboard(runtime, scope: Scope, options):
    from nonebot.adapters.qq.models.common import MessageKeyboard

    _, _, _, user = scope
    rows = []
    for label, kind, feature, args, sub_id in options:
        if not allowed(runtime, scope, feature):
            continue
        token = actions.issue(scope, kind, feature, args, sub_id)
        rows.append(
            {
                "id": token,
                "render_data": {"label": label[:10], "visited_label": label[:10], "style": 1},
                "action": {
                    "type": 1,
                    "data": token,
                    "permission": {"type": 0, "specify_user_ids": [user]},
                    "unsupport_tips": "请使用原命令",
                },
            }
        )
    if not rows:
        return None
    return MessageKeyboard.model_validate(
        {"content": {"rows": [{"buttons": rows[i : i + 3]} for i in range(0, len(rows), 3)]}}
    )


def interaction_buttons(runtime, bot_id, group_id, user_id, feature, arguments, *, app_id):
    scope = (app_id, bot_id, group_id, user_id)
    if not enabled(runtime) or not _supported(scope) or not allowed(runtime, scope, feature):
        return None
    options = []

    def query(label, name, args=""):
        options.append((label, "query", name, args, None))

    def preview(label, rule):
        if group_id:
            options.append((label, "preview", "subscribe", rule, None))

    if feature in FISSURE_FEATURES:
        try:
            rule = fissure_rule_for_feature(feature, arguments)
        except ValueError:
            return None
        normalized = fissure_arguments(rule)
        for name, label in FISSURE_FEATURES.items():
            if name != feature:
                query(label, name, normalized)
        for label, key in (("筛纪元", "tier"), ("筛任务", "mission"), ("筛地区", "planet")):
            options.append((label, "picker", feature, f"{key}:0|{normalized}", None))
        if normalized:
            query("清除筛选", feature)
        preview("订阅", (FISSURE_FEATURES[feature] + " " + normalized).strip())
    elif feature == "plains" and not arguments:
        preview("夜灵提醒", "夜灵")
    elif feature in {"arbitration", "today_arbitration", "efficient_arbitration"}:
        for label, target in (
            ("当前仲裁", "arbitration"),
            ("今日仲裁", "today_arbitration"),
            ("高效仲裁", "efficient_arbitration"),
        ):
            if target != feature:
                query(label, target)
        preview("订阅仲裁", "仲裁")
    elif feature in {"market", "trend"} and arguments.strip():
        query("成交趋势", "trend", arguments) if feature == "market" else query(
            "市场挂单", "market", arguments
        )
    elif feature in {"riven_ranking", "rolled_riven_ranking"}:
        try:
            page, order = parse_riven_ranking(arguments)
        except UserInputError:
            return None
        suffix = " 热度" if order == "popularity" else ""
        if page > 1:
            query("上一页", feature, f"{page - 1}{suffix}")
        if page < 999999:
            query("下一页", feature, f"{page + 1}{suffix}")
        query("按价格" if suffix else "按热度", feature, "1" if suffix else "1 热度")
        query(
            "未洗" if feature == "rolled_riven_ranking" else "已洗",
            "riven_ranking" if feature == "rolled_riven_ranking" else "rolled_riven_ranking",
            "1" + suffix,
        )
    elif feature in {
        "bounty_summary",
        "bounties",
        "venus_bounties",
        "deimos_bounties",
        "sanctum_bounties",
        "zariman_bounties",
        "hex_bounties",
    }:
        for region, target in (
            ("地球", "bounties"),
            ("金星", "venus_bounties"),
            ("火卫二", "deimos_bounties"),
            ("圣所", "sanctum_bounties"),
            ("扎里曼", "zariman_bounties"),
            ("1999", "hex_bounties"),
        ):
            if target != feature:
                query(region, target)
    elif feature == "relic" and arguments.strip():
        # Relic names are valid relic queries, not market item query operands.
        return None
    elif feature == "list_subscriptions" and group_id and not arguments:
        for sub in runtime.subscriptions.store.list_for(bot_id, group_id, user_id)[:9]:
            options.append(
                (f"取消 #{sub.number}", "cancel_preview", "unsubscribe", str(sub.number), sub.id)
            )
    return _keyboard(runtime, scope, options)


def fissure_picker(runtime, scope, feature, arguments):
    section, current = arguments.split("|", 1)
    key, page = section.split(":", 1)
    page = int(page)
    rule = fissure_rule_for_feature(feature, current)
    label, values = {
        "tier": ("纪元", list(TIERS)),
        "mission": ("任务", sorted(MISSIONS - {"殲滅"})),
        "planet": ("地区", sorted(PLANETS)),
    }[key]
    limit = 12
    options = [
        (value, "query", feature, fissure_arguments({**rule, key: chosen}), None)
        for value, chosen in [
            ("不限" + label, ""),
            *[(v, v) for v in values[page * limit : (page + 1) * limit]],
        ]
    ]
    if page > 0:
        options.append(("上一页", "picker", feature, f"{key}:{page - 1}|{current}", None))
    if (page + 1) * limit < len(values):
        options.append(("下一页", "picker", feature, f"{key}:{page + 1}|{current}", None))
    return label, _keyboard(runtime, scope, options)


async def send_interaction_buttons(bot, event, buttons, text="操作"):
    """Only call after a successful normal reply. Never turn send failure into query failure."""
    if buttons is None:
        return False
    from nonebot.adapters.qq import MessageSegment as QQSegment
    from nonebot.adapters.qq.event import (
        C2CMessageCreateEvent,
        GroupMessageCreateEvent,
        InteractionCreateEvent,
    )

    if not isinstance(
        event, (C2CMessageCreateEvent, GroupMessageCreateEvent, InteractionCreateEvent)
    ):
        return False
    if isinstance(event, InteractionCreateEvent) and _event_scope(bot, event) is None:
        return False

    # One passive response reserved per keyboard. Interaction event itself uses event_id.
    if isinstance(event, (C2CMessageCreateEvent, GroupMessageCreateEvent)):
        budget = 4 if isinstance(event, C2CMessageCreateEvent) else 5
        if event._reply_seq >= budget:
            return False
    try:
        escaped = (
            re.sub(r"([\\`*_{}\[\]()<>#+!|])", r"\\\1", text).replace("<", "＜").replace(">", "＞")
        )
        await bot.send(event, QQSegment.markdown(escaped) + QQSegment.keyboard(buttons))
        return True
    except Exception as exc:
        logger.info("QQ 可选键盘不可用 (%s)", type(exc).__name__)
        return False


def _event_scope(bot, event):
    app = str(bot.bot_info.id)
    if event.application_id != app or event.version != 1 or not event.event_id:
        return None
    # Bot.send routes InteractionCreateEvent using the target ID fields, rather
    # than chat_type. Reject any conflicting target before a scoped action.
    if event.channel_id or event.guild_id:
        return None
    if event.chat_type == 1 and event.group_openid and event.group_member_openid:
        return app, str(bot.self_id), "qq-group:" + event.group_openid, event.group_member_openid
    if event.chat_type == 2 and event.user_openid and not event.group_openid:
        return app, str(bot.self_id), None, event.user_openid
    return None


async def handle_interaction(bot, event, runtime, reply):
    from ..commands.router import dispatch

    app = str(bot.bot_info.id)
    if not actions.claim_event(app, event.id):
        return
    scope = _event_scope(bot, event)
    token = event.data.resolved.button_data or ""
    action = actions.take(token, scope) if scope is not None and enabled(runtime) else None
    valid = action is not None and allowed(runtime, scope, action.feature)
    # Always ACK our own callback promptly; no logs with opaque identifiers or arguments.
    try:
        await bot.put_interaction(interaction_id=event.id, code=0 if valid else 4)
    except Exception:
        return
    if not valid:
        return
    _, bot_id, group_id, user_id = scope
    subscriber = (bot_id, group_id, user_id) if group_id else None
    if not allowed(runtime, scope, action.feature):
        return

    async def plain(text):
        await reply(bot, event, Message(MessageSegment.text(text)))

    # A mutation is authorized by a separate explicit confirmation, not a query click.
    if action.kind == "picker":
        title, buttons = fissure_picker(runtime, scope, action.feature, action.arguments)
        await send_interaction_buttons(bot, event, buttons, title)
    elif action.kind == "preview":
        spec = parse_rule(action.arguments)
        title = "订阅 " + describe(spec.kind, spec.rule)
        buttons = _keyboard(
            runtime, scope, [("确认订阅", "subscribe", "subscribe", action.arguments, None)]
        )
        if not await send_interaction_buttons(bot, event, buttons, title):
            await plain("未订阅")
    elif action.kind == "cancel_preview":
        sub = (
            next(
                (
                    s
                    for s in runtime.subscriptions.store.list_for(*subscriber)
                    if s.id == action.subscription_id
                ),
                None,
            )
            if subscriber
            else None
        )
        if sub is None:
            await plain("该订阅已不存在")
            return
        title = f"取消 #{sub.number} {sub.label}"
        buttons = _keyboard(
            runtime, scope, [("确认取消", "cancel", "unsubscribe", str(sub.number), sub.id)]
        )
        if not await send_interaction_buttons(bot, event, buttons, title):
            await plain("未取消订阅")
    elif action.kind == "cancel":
        removed = subscriber and runtime.subscriptions.store.remove(
            action.subscription_id, *subscriber
        )
        await plain("已取消订阅" if removed else "该订阅已不存在")
    else:
        result = await dispatch(action.feature, action.arguments, subscriber=subscriber)

        await reply(bot, event, result, feature=action.feature)
        if action.kind == "query" and result["image"]:
            buttons = interaction_buttons(
                runtime,
                bot_id,
                group_id,
                user_id,
                action.feature,
                action.arguments,
                app_id=scope[0],
            )
            await send_interaction_buttons(bot, event, buttons)


def setup_interactions(reply):
    from nonebot import on_notice
    from nonebot.adapters import Event
    from nonebot.adapters.qq import Bot
    from nonebot.adapters.qq.event import InteractionCreateEvent

    from ..bootstrap import get_runtime

    async def rule(event: Event):
        return (
            isinstance(event, InteractionCreateEvent)
            and event.type in {11, 12}
            and (event.data.resolved.button_data or "").startswith(PREFIX)
        )

    matcher = on_notice(rule=rule, priority=10, block=True)

    @matcher.handle()
    async def run(bot: Bot, event: InteractionCreateEvent):
        try:
            await handle_interaction(bot, event, get_runtime(), reply)
        except Exception as exc:
            logger.warning("QQ 交互执行失败 (%s)", type(exc).__name__)
