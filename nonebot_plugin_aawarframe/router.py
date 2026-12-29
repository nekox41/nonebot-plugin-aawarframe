"""Unified matcher and in-process Warframe query dispatch.

The NoneBot Bot/Event abstractions handle input. Platform-specific media and
unprompted notifications are kept as small lazy-loaded boundaries.
"""

import asyncio
import importlib.util
import logging
import os
import re
import shutil
import sys
from collections import OrderedDict
from dataclasses import replace
from datetime import datetime, timezone
from enum import IntEnum
from pathlib import Path
from time import monotonic

from nonebot import get_bots, get_driver, on_message
from nonebot.adapters import Bot, Event
from nonebot.typing import T_State

from nonebot_plugin_aawarframe.bootstrap import get_runtime
from nonebot_plugin_aawarframe.commands.router import dispatch, response
from nonebot_plugin_aawarframe.infrastructure.riven_ocr import MAX_ANALYSES
from nonebot_plugin_aawarframe.models.errors import UserInputError
from nonebot_plugin_aawarframe.protocols.message import Message, MessageSegment
from nonebot_plugin_aawarframe.services.riven_detector import riven_confidence

logger = logging.getLogger(__name__)
_task: asyncio.Task | None = None
MAX_PASSIVE_ANALYSES = max(1, MAX_ANALYSES // 2)
MAX_PASSIVE_IMAGES = 2
MAX_PASSIVE_IMAGE_BYTES = 24 * 1024 * 1024


# The platform may redeliver message events (especially after reconnect). Bound
# the in-process replay window; stable subscription uniqueness still protects
# writes after restart.
_recent_messages: OrderedDict[tuple[str, str, str, str], float] = OrderedDict()


def first_event(bot: Bot, event: Event, lane: str) -> bool:
    event_id = getattr(event, "id", None)
    if event_id is None:
        return True
    bot_id, group_id, user_id = session(bot, event)
    key = (bot_id, group_id or user_id, str(event_id), lane)
    now = monotonic()
    while _recent_messages and next(iter(_recent_messages.values())) <= now - 600:
        _recent_messages.popitem(last=False)
    if key in _recent_messages:
        return False
    _recent_messages[key] = now
    if len(_recent_messages) > 8192:
        _recent_messages.popitem(last=False)
    return True


def protocol(bot: Bot) -> str | None:
    name = getattr(bot, "type", None)
    return "qq" if name == "QQ" else None


def session(bot: Bot, event: Event):
    if protocol(bot) == "qq":
        from nonebot.adapters.qq import DirectMessageCreateEvent

        if isinstance(event, DirectMessageCreateEvent):
            return str(bot.self_id), None, event.get_user_id()
        group = getattr(event, "group_openid", None)
        if group:
            return str(bot.self_id), "qq-group:" + str(group), event.get_user_id()
        channel = getattr(event, "channel_id", None)
        if channel and getattr(event, "guild_id", None):
            return str(bot.self_id), "qq-channel:" + str(channel), event.get_user_id()
        return str(bot.self_id), None, event.get_user_id()
    raise ValueError("仅支持 QQ 官方机器人")


async def read_image(bot: Bot, event: Event) -> bytes:
    if protocol(bot) == "qq":
        from .media_qq import download_image

        message = event.get_message()
        images = [item for item in message if item.type == "image"]
        if not images:
            quoted = getattr(event, "get_reply_message", lambda: None)()
            if quoted:
                images = [item for item in quoted if item.type == "image"]
        if len(images) != 1:
            raise ValueError("请附上或引用一张紫卡图片。")
        url = images[0].data.get("url")
        data = await download_image(url) if isinstance(url, str) else None
        if data is None:
            raise ValueError("无法下载紫卡图片，请重新发送。")
        return data
    raise ValueError("当前适配器尚不支持图片 OCR。")


async def read_message_images(bot: Bot, event: Event) -> list[bytes]:
    """提取有限数量的消息正文图片，限制累计字节数并忽略引用消息。"""
    if protocol(bot) == "qq":
        from .media_qq import download_image

        results = []
        total_bytes = 0
        examined = 0
        for item in event.get_message():
            if item.type != "image":
                continue
            if examined >= MAX_PASSIVE_IMAGES:
                break
            examined += 1
            url = item.data.get("url")
            if not isinstance(url, str):
                continue
            try:
                data = await download_image(url)
            except Exception:
                continue
            if data is None:
                continue
            if total_bytes + len(data) > MAX_PASSIVE_IMAGE_BYTES:
                break
            results.append(data)
            total_bytes += len(data)
        return results
    return []


def _event_message_id(bot: Bot, event: Event) -> str | None:
    msg_id = getattr(event, "id", None)
    return str(msg_id) if msg_id is not None else None


def _ocr_dependencies_available(ocr_python: str | None = None) -> bool:
    if importlib.util.find_spec("PIL") is None or importlib.util.find_spec("numpy") is None:
        return False
    if ocr_python:
        current = Path(os.path.abspath(sys.executable))
        configured = Path(os.path.abspath(ocr_python))
        if configured != current:
            return configured.exists() or shutil.which(ocr_python) is not None
    return (
        importlib.util.find_spec("rapidocr") is not None
        and importlib.util.find_spec("onnxruntime") is not None
    )


def convert(message: Message, kind: str):
    if kind == "qq":
        from nonebot.adapters.qq import Message as NativeMessage
        from nonebot.adapters.qq import MessageSegment as Segment

        pages, current, has_media = [], NativeMessage(), False
        for item in message:
            if item.type == "image":
                if has_media:
                    pages.append(current)
                    current, has_media = NativeMessage(), False
                image = item.data["file"]
                current += (
                    Segment.file_image(image) if isinstance(image, bytes) else Segment.image(image)
                )
                has_media = True
            elif item.type == "text":
                current += Segment.text(item.data["text"])
            elif item.type == "at":
                current += Segment.mention_user(str(item.data["qq"]))
            elif item.type == "reply":
                current += Segment.reference(str(item.data["id"]))
        if current:
            pages.append(current)
        return pages
    raise ValueError("不支持的适配器")


def continuation_scope(bot, event):
    bot_id, group_id, user_id = session(bot, event)
    # C2C and guild direct messages are different identity spaces.
    guild_dm = getattr(event, "guild_id", None) if group_id is None else None
    return (bot_id, group_id, user_id, guild_dm)


def _continuation_prefix():
    starts = sorted(set(get_driver().config.command_start))
    return "/" if "/" in starts else (starts[0] if starts else "")


def continuation_token(text, starts):
    for start in sorted(set(starts), key=len, reverse=True):
        if text.startswith(start):
            result = re.fullmatch(r"续页\s+([A-Za-z0-9_-]{12})", text[len(start) :].strip())
            if result:
                return result[1]
    return None


async def reply(bot: Bot, event: Event, message: Message, *, feature=None):
    await _reply_pages(bot, event, convert(message, protocol(bot)), feature=feature)


async def _reply_pages(bot, event, pages, *, feature=None):
    from .protocols.continuation import cache

    bot_id, group_id, user_id = session(bot, event)
    if not group_allowed(bot_id, group_id):
        return
    budget = 5 if group_id and group_id.startswith("qq-group:") else 4 if group_id is None else 20
    remaining_budget = max(0, budget - getattr(event, "_reply_seq", 0))
    token = None
    if len(pages) > remaining_budget and remaining_budget:
        from nonebot.adapters.qq import Message as NativeMessage
        from nonebot.adapters.qq import MessageSegment as Segment

        sent_count = remaining_budget - 1
        omitted = pages[sent_count:]
        # Unknown/non-ACL-checked callbacks must not keep private result data.
        if feature and get_runtime().control.permits_feature(feature, user_id, group_id):
            token = cache.put(continuation_scope(bot, event), feature, omitted)
        hint = (
            f"剩余 {len(omitted)} 页：{_continuation_prefix()}续页 {token}"
            if token
            else f"QQ 回复上限：另有 {len(omitted)} 页未发送。"
        )
        pages = pages[:sent_count] + [NativeMessage(Segment.text(hint))]
    try:
        for page in pages[:remaining_budget]:
            if not group_allowed(bot_id, group_id):
                if token:
                    cache.drop(token)
                return
            await bot.send(event, page)
    except BaseException:
        if token:
            cache.drop(token)
        raise


async def continue_reply(bot, event, token):
    from .protocols.continuation import cache

    bot_id, group_id, user_id = session(bot, event)
    if not group_allowed(bot_id, group_id):
        return
    entry = cache.take(
        token,
        continuation_scope(bot, event),
        lambda feature: get_runtime().control.permits_feature(feature, user_id, group_id),
    )
    if not entry:
        await bot.send(event, "续页已失效。")
        return
    await _reply_pages(bot, event, entry.pages, feature=entry.feature)


def group_allowed(bot_id, group_id):
    if not group_id or not group_id.startswith(("qq-group:", "qq-channel:")):
        return True
    return get_runtime().control.group_enabled(bot_id, group_id)


SEND_SLOTS = 8
SEND_TIMEOUT = 20


class DeliveryOutcome(IntEnum):
    SKIPPED = 0
    SENT = 1
    TEXT_WITHOUT_MENTIONS = 2
    PARTIAL_MENTIONS = 3


def _now():
    return datetime.now(timezone.utc)


def _mentions(members, kind):
    users = dict.fromkeys(item.user_id.strip() for item in members if item.user_id)
    for user in users:
        if not user or user.casefold() in {"0", "all", "@everyone", "*"}:
            continue
        yield MessageSegment.at(user)


async def deliver(bot: Bot, item, *, group=None, bodies=None) -> DeliveryOutcome:
    """仅在同一个事件内共享正文；提及和原生消息始终独立构造。"""
    service = get_runtime().subscriptions
    members = group if group is not None else [item]
    kind, bot_id, target = item.target
    if (
        kind != "qq"
        or not group_allowed(bot_id, target)
        or not service.store.live_claims(members, _now())
    ):
        return DeliveryOutcome.SKIPPED

    if target.startswith("qq-group:"):
        from nonebot.adapters.qq.exception import ActionFailed

        from .protocols.qq import group_notice, has_valid_member_id, plain_notice, reserve_active

        # Group subscriptions use one atomic native Markdown message, containing
        # exact member mentions. No material upload or duplicate image message.
        live = service.store.live_claims(members, _now())
        if not live or not group_allowed(bot_id, target):
            return DeliveryOutcome.SKIPPED
        reserve_active(str(bot_id), target)
        safe = item
        if item.kind == "market_user" and " · 新卖单价格 " not in item.detail:
            safe = replace(item, detail="出现更低价的新卖单")
        card = service._notification_card(replace(safe, rule={}), _now())
        notice = replace(
            safe,
            title=card.title,
            detail=card.subscription_notice.detail if card.subscription_notice else safe.detail,
        )
        async with asyncio.timeout(SEND_TIMEOUT):
            try:
                await bot.send_to_group(
                    group_openid=target.removeprefix("qq-group:"),
                    message=group_notice(live, notice),
                )
            except ActionFailed as exc:
                # Explicit Markdown capability rejection permits text fallback; never
                # retry as a new message on unknown delivery or global access denial.
                if exc.code not in (304036, 40034127):
                    raise
                if not service.store.live_claims(live, _now()) or not group_allowed(bot_id, target):
                    return DeliveryOutcome.SKIPPED
                reserve_active(str(bot_id), target)
                await bot.send_to_group(
                    group_openid=target.removeprefix("qq-group:"),
                    message=plain_notice(notice),
                )
                return DeliveryOutcome.TEXT_WITHOUT_MENTIONS
        if not all(has_valid_member_id(member.user_id) for member in live):
            return DeliveryOutcome.PARTIAL_MENTIONS
        return DeliveryOutcome.SENT

    if bodies is None:
        body = await service.event_body(item, _now())
    else:
        if item.event not in bodies:
            bodies[item.event] = asyncio.create_task(service.event_body(item, _now()))
        body = await asyncio.shield(bodies[item.event])

    async with asyncio.timeout(SEND_TIMEOUT):
        for number, page in enumerate(convert(body, kind)):
            live = service.store.live_claims(members, _now())
            if not live or not group_allowed(bot_id, target):
                return DeliveryOutcome.SKIPPED
            if number == 0:
                mentions = Message(_mentions(live, kind))
                if mentions:
                    page = convert(mentions, kind)[0] + page
            await bot.send_to_channel(channel_id=target.removeprefix("qq-channel:"), message=page)
    return DeliveryOutcome.SENT


async def _send_group(bot, group, store, bodies):
    try:
        sent = await deliver(bot, group[0], group=group, bodies=bodies)
    except Exception as exc:
        logger.warning("订阅通知发送失败：%s", type(exc).__name__)
        store.finish_group(group, _now(), error=type(exc).__name__)
    else:
        delivery_note = {
            DeliveryOutcome.TEXT_WITHOUT_MENTIONS: "QQ Markdown 被拒绝：普通文本已发送，未提及订阅成员",
            DeliveryOutcome.PARTIAL_MENTIONS: "部分订阅成员 OpenID 无效，未能完整提及",
        }.get(sent, "")
        if delivery_note:
            logger.warning("订阅通知降级：%s", delivery_note)
        store.finish_group(group, _now(), skipped=not sent, delivery_note=delivery_note)


async def notifications():
    # 只领取有可用槽位的群。一个群完成就补位，不等待整批中最慢的一群。
    active = {}
    bodies = {}
    try:
        while True:
            try:
                bots = {
                    (protocol(bot), str(bot.self_id)): bot
                    for bot in get_bots().values()
                    if protocol(bot) is not None
                }
                store = get_runtime().subscriptions.store
                for target, task in list(active.items()):
                    if task.done():
                        del active[target]
                        task.result()
                if bodies:
                    pending = store.pending_events()
                    for key, task in list(bodies.items()):
                        if task.done() and (key not in pending or task.exception() is not None):
                            del bodies[key]
                groups = store.claim_groups(_now(), bots, active, SEND_SLOTS - len(active))
                for group in groups:
                    target = group[0].target
                    active[target] = asyncio.create_task(
                        _send_group(bots[target[:2]], group, store, bodies)
                    )
                if active:
                    await asyncio.wait(
                        active.values(), timeout=5, return_when=asyncio.FIRST_COMPLETED
                    )
                    continue
            except Exception:
                logger.exception("订阅发送任务异常")
            await asyncio.sleep(5)
    finally:
        tasks = [*active.values(), *bodies.values()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


def setup():
    from .protocols.interactions import setup_interactions

    setup_interactions(reply)

    async def rule(bot: Bot, event: Event, state: T_State) -> bool:
        if protocol(bot) is None:
            return False
        bot_id, group_id, user_id = session(bot, event)
        try:
            if group_id and group_id.startswith(("qq-group:", "qq-channel:")):
                get_runtime().control.observe_group(bot_id, group_id)
            if not group_allowed(bot_id, group_id):
                return False
            starts = set(get_driver().config.command_start)
            text = event.get_plaintext().lstrip()
            token = continuation_token(text, starts)
            if token:
                route = ("_continuation", token)
            else:
                route = get_runtime().control.route(
                    text,
                    starts,
                    user_id,
                    group_id,
                )
        except Exception:
            logger.exception("Warframe 命令解析失败")
            return False
        if route is None or not first_event(bot, event, "command"):
            return False
        state["aawf_route"] = route
        return True

    matcher = on_message(rule=rule, block=True, priority=10)

    @matcher.handle()
    async def handle(bot: Bot, event: Event, state: T_State):
        feature, arguments = state["aawf_route"]
        bot_id, group_id, user_id = session(bot, event)
        if feature == "_continuation":
            await continue_reply(bot, event, arguments)
            await matcher.finish()
            return
        try:
            image = None
            if feature == "riven_analysis":
                ocr = get_runtime().ocr
                async with ocr.admission():
                    async with asyncio.timeout(25):
                        async with ocr.download_slots:
                            image = await read_image(bot, event)
                    message = await dispatch(
                        feature,
                        arguments,
                        image,
                        subscriber=(bot_id, group_id, user_id) if group_id else None,
                    )
            else:
                message = await dispatch(
                    feature,
                    arguments,
                    subscriber=(bot_id, group_id, user_id) if group_id else None,
                )
            await reply(bot, event, message, feature=feature)
            from .protocols.interactions import interaction_buttons, send_interaction_buttons

            if message["image"]:
                buttons = interaction_buttons(
                    get_runtime(),
                    bot_id,
                    group_id,
                    user_id,
                    feature,
                    arguments,
                    app_id=str(getattr(getattr(bot, "bot_info", None), "id", bot_id)),
                )
                if buttons is not None:
                    await send_interaction_buttons(bot, event, buttons)
        except ValueError as exc:
            if group_allowed(bot_id, group_id):
                await bot.send(event, str(exc))
        except Exception:
            logger.exception("Warframe 命令执行或发送失败")
            try:
                if group_allowed(bot_id, group_id):
                    await bot.send(event, "查询暂不可用，请稍后重试。")
            except Exception:
                logger.warning("文本回退失败", exc_info=True)
        await matcher.finish()

    async def passive_rule(bot: Bot, event: Event) -> bool:
        if protocol(bot) is None:
            return False
        if not any(item.type == "image" for item in event.get_message()):
            return False
        bot_id, group_id, user_id = session(bot, event)
        if group_id and group_id.startswith(("qq-group:", "qq-channel:")):
            get_runtime().control.observe_group(bot_id, group_id)
        if user_id == bot_id or not group_allowed(bot_id, group_id):
            return False
        runtime = get_runtime()
        config = getattr(runtime, "config", None)
        if not getattr(config, "aawarframe_riven_passive", False):
            return False
        if not _ocr_dependencies_available(getattr(config, "aawarframe_ocr_python", None)):
            return False
        control = runtime.control
        if not control.settings.acl.permits(user_id, group_id):
            return False
        riven_cmd = next(
            (c for c in control.settings.commands if c.feature == "riven_analysis"), None
        )
        if riven_cmd is not None and (
            not riven_cmd.enabled or not riven_cmd.acl.permits(user_id, group_id)
        ):
            return False
        return runtime.ocr.pending < MAX_PASSIVE_ANALYSES and first_event(bot, event, "passive")

    passive_matcher = on_message(rule=passive_rule, block=False, priority=50)

    @passive_matcher.handle()
    async def passive_handle(bot: Bot, event: Event):
        runtime = get_runtime()
        ocr = runtime.ocr
        try:
            # 先原子占用被动识别配额，再下载媒体；与主动 OCR 共用全局计数。
            async with ocr.admission(max_pending=MAX_PASSIVE_ANALYSES):
                async with asyncio.timeout(25):
                    async with ocr.download_slots:
                        images = await read_message_images(bot, event)
                if not images:
                    return

                _, group_id, user_id = session(bot, event)
                scope = group_id or f"user:{user_id}"
                threshold = runtime.config.aawarframe_riven_passive_threshold
                cooldown = runtime.config.aawarframe_riven_passive_cooldown
                msg_id = _event_message_id(bot, event)

                for image in images:
                    # 模板匹配是同步 CPU 工作，不能阻塞 NoneBot 的事件循环。
                    hit = await asyncio.to_thread(riven_confidence, image)
                    if hit is None:
                        continue
                    score, dhash = hit
                    if score < threshold:
                        continue
                    if runtime.riven_cooldown.seen_recently(scope, image, dhash, cooldown):
                        continue
                    runtime.riven_cooldown.mark(scope, image, dhash, cooldown)
                    try:
                        card = await runtime.riven_analysis.query(image)
                    except Exception:
                        logger.debug("被动紫卡识别未通过校验 (score=%.3f)", score, exc_info=True)
                        continue

                    rendered = await response(card, runtime)
                    out = Message()
                    if msg_id is not None and (getattr(event, "channel_id", None)):
                        out.append(MessageSegment.reply(msg_id))
                    out.extend(rendered)
                    try:
                        await reply(bot, event, out, feature="riven_analysis")
                    except Exception:
                        logger.debug("被动紫卡回复发送失败", exc_info=True)
        except UserInputError:
            # 被动识别队列已满时静默丢弃，不影响正常群聊。
            return
        except Exception:
            logger.debug("被动紫卡识别任务失败", exc_info=True)

    driver = get_driver()

    @driver.on_startup
    async def startup():
        global _task
        if _task is None or _task.done():
            _task = asyncio.create_task(notifications(), name="aawf-delivery")

    @driver.on_shutdown
    async def shutdown():
        global _task
        if _task is not None:
            _task.cancel()
            await asyncio.gather(_task, return_exceptions=True)
            _task = None
