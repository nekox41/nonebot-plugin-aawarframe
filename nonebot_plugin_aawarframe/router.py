"""Unified matcher and in-process Warframe query dispatch.

The NoneBot Bot/Event abstractions handle input. Platform-specific media and
unprompted notifications are kept as small lazy-loaded boundaries.
"""

import asyncio
import importlib.util
import logging
import os
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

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


def protocol(bot: Bot) -> str | None:
    name = getattr(bot, "type", None)
    return "qq" if name == "QQ" else "onebot" if name == "OneBot V11" else None


def session(bot: Bot, event: Event):
    if protocol(bot) == "qq":
        group = getattr(event, "group_openid", None)
        if group:
            return str(bot.self_id), "qq-group:" + str(group), event.get_user_id()
        channel = getattr(event, "channel_id", None)
        if channel and getattr(event, "guild_id", None):
            return str(bot.self_id), "qq-channel:" + str(channel), event.get_user_id()
        return str(bot.self_id), None, event.get_user_id()
    group = getattr(event, "group_id", None)
    return str(bot.self_id), str(group) if group is not None else None, event.get_user_id()


async def read_image(bot: Bot, event: Event) -> bytes:
    if protocol(bot) == "onebot":
        from .media_onebot import message_image

        return await message_image(bot, event)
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
    if protocol(bot) == "onebot":
        from .media_onebot import extract_message_images

        return await extract_message_images(
            bot,
            event,
            max_images=MAX_PASSIVE_IMAGES,
            max_total_bytes=MAX_PASSIVE_IMAGE_BYTES,
        )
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
    if protocol(bot) == "qq":
        msg_id = getattr(event, "id", None) or getattr(event, "message_id", None)
    else:
        msg_id = getattr(event, "message_id", None)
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
    if kind == "onebot":
        from nonebot.adapters.onebot.v11 import Message as NativeMessage
        from nonebot.adapters.onebot.v11 import MessageSegment as Segment

        result = NativeMessage()
        for item in message:
            if item.type == "text":
                result += Segment.text(item.data["text"])
            elif item.type == "image":
                result += Segment.image(item.data["file"])
            elif item.type == "at":
                result += Segment.at(item.data["qq"])
            elif item.type == "reply":
                result += Segment.reply(int(item.data["id"]))
        return [result]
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


async def reply(bot: Bot, event: Event, message: Message):
    bot_id, group_id, _ = session(bot, event)
    if not group_allowed(bot_id, group_id):
        return
    for page in convert(message, protocol(bot)):
        if not group_allowed(bot_id, group_id):
            return
        await bot.send(event, page)


def group_allowed(bot_id, group_id):
    if not group_id or not group_id.startswith("qq-group:"):
        return True
    return get_runtime().control.group_enabled(bot_id, group_id)


SEND_SLOTS = 8
SEND_TIMEOUT = 20


def _now():
    return datetime.now(timezone.utc)


def _mentions(members, kind):
    users = dict.fromkeys(item.user_id.strip() for item in members if item.user_id)
    for user in users:
        if not user or user.casefold() in {"0", "all", "@everyone", "*"}:
            continue
        if kind == "onebot" and not (user.isascii() and user.isdecimal() and user.strip("0")):
            continue
        yield MessageSegment.at(user)


async def deliver(bot: Bot, item, *, group=None, bodies=None) -> bool:
    """仅在同一个事件内共享正文；提及和原生消息始终独立构造。"""
    service = get_runtime().subscriptions
    members = group if group is not None else [item]
    kind, bot_id, target = item.target
    if not group_allowed(bot_id, target) or not service.store.live_claims(members, _now()):
        return False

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
                return False
            if number == 0:
                mentions = Message(_mentions(live, kind))
                if mentions:
                    page = convert(mentions, kind)[0] + page
            if kind == "onebot":
                await bot.send_group_msg(group_id=int(target), message=page)
            elif target.startswith("qq-group:"):
                await bot.send_to_group(group_openid=target.removeprefix("qq-group:"), message=page)
            else:
                await bot.send_to_channel(
                    channel_id=target.removeprefix("qq-channel:"), message=page
                )
    return True


async def _send_group(bot, group, store, bodies):
    try:
        sent = await deliver(bot, group[0], group=group, bodies=bodies)
    except Exception as exc:
        logger.exception("订阅通知发送失败")
        store.finish_group(group, _now(), error=type(exc).__name__)
    else:
        store.finish_group(group, _now(), skipped=not sent)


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
    async def rule(bot: Bot, event: Event, state: T_State) -> bool:
        if protocol(bot) is None:
            return False
        bot_id, group_id, user_id = session(bot, event)
        try:
            if group_id and group_id.startswith("qq-group:"):
                get_runtime().control.observe_group(bot_id, group_id)
            if not group_allowed(bot_id, group_id):
                return False
            route = get_runtime().control.route(
                event.get_plaintext().lstrip(),
                set(get_driver().config.command_start),
                user_id,
                group_id,
            )
        except Exception:
            logger.exception("Warframe 命令解析失败")
            return False
        if route is None:
            return False
        state["aawf_route"] = route
        return True

    matcher = on_message(rule=rule, block=True, priority=10)

    @matcher.handle()
    async def handle(bot: Bot, event: Event, state: T_State):
        feature, arguments = state["aawf_route"]
        bot_id, group_id, user_id = session(bot, event)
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
            await reply(bot, event, message)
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
        if group_id and group_id.startswith("qq-group:"):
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
        return runtime.ocr.pending < MAX_PASSIVE_ANALYSES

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
                    if msg_id is not None and (
                        protocol(bot) == "onebot" or getattr(event, "channel_id", None)
                    ):
                        out.append(MessageSegment.reply(msg_id))
                    out.extend(rendered)
                    try:
                        await reply(bot, event, out)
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
