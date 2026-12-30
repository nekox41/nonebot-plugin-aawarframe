# Desc: 实现 commands 层的 router 功能。
# Date: 2026-11-15
# Author: Aameow

import asyncio
import logging

from ..bootstrap import get_runtime
from ..localization.riven_attributes import attributes
from ..models.common import Card, utcnow
from ..models.errors import UserInputError, WikiAuthError, WikiChallengeError, WikiGateError
from ..protocols.message import Message, MessageSegment
from ..rendering.viewmodels import fallback_text, wiki_text
from ..services.bounties import BOUNTY_FEATURES
from ..services.fissures import filter_fissure_card
from ..services.public_weeklies import PUBLIC_WEEKLY_FEATURES, classify
from ..services.translation import translate_item
from ..services.vendor_rotations import FEATURES as VENDOR_FEATURES
from ..subscriptions.rules import FISSURE_FEATURES, fissure_rule_for_feature
from .parsing import (
    FISSURE_MODE_ARGUMENTS,
    FISSURE_USAGE,
    parse_bounty_index,
    parse_fissure_mode,
    parse_market_query,
    parse_relic_query,
    parse_riven_market,
    parse_riven_ranking,
    parse_riven_statistics_query,
    parse_riven_values,
    parse_trend_query,
    parse_wiki_query,
)

logger = logging.getLogger(__name__)


async def response(card: Card, runtime) -> Message:
    try:
        images = await runtime.renderer.render(card)
        return Message([MessageSegment.image(image) for image in images])
    except Exception:
        logger.exception("图片渲染失败，回退文本")
        return Message(MessageSegment.text(fallback_text(card)))


def _help_command_names(commands) -> list[str]:
    names = []
    for command in commands:
        if command.feature == "fissures":
            names.extend(
                f"{command.name} {argument}".strip() for argument in FISSURE_MODE_ARGUMENTS.values()
            )
        elif command.feature not in FISSURE_FEATURES:
            names.append(command.name)
    return names


async def dispatch(
    feature: str,
    arguments: str = "",
    image: bytes | None = None,
    *,
    subscriber: tuple[str, str, str] | None = None,
    legacy_fissure_query: bool = False,
) -> Message:
    runtime = get_runtime()
    try:
        if feature in {"subscribe", "list_subscriptions", "unsubscribe"}:
            text = await runtime.subscriptions.handle(feature, arguments, subscriber)
            if feature == "list_subscriptions":
                card = runtime.subscriptions.list_card(subscriber)
                if card is not None:
                    return await response(card, runtime)
            return Message(MessageSegment.text(text))
        if feature == "riven_analysis":
            if image is None:
                raise UserInputError("请附上或引用一张紫卡图片。")
            card = await runtime.riven_analysis.query(image, arguments)
        elif feature == "help":
            if arguments.strip():
                raise UserInputError("用法：帮助")
            card = Card(
                title="帮助",
                source="命令列表",
                command_names=_help_command_names(runtime.control.settings.commands),
            )
        elif feature == "riven_attributes":
            if arguments.strip():
                raise UserInputError("用法：词条")
            card = Card(
                title="紫卡词条",
                source="词条映射",
                attribute_rows=[
                    (" / ".join([a["short"], *a.get("short_aliases", [])]), a["name"])
                    for a in attributes().values()
                ],
            )
        elif feature == "riven_ranking" and any(
            token != "热度" and not (token.isascii() and token.isdecimal())
            for token in arguments.split()
        ):
            card = await runtime.rivens.statistics(parse_riven_statistics_query(arguments))
        elif feature in {"riven_ranking", "rolled_riven_ranking"}:
            page, sort_by = parse_riven_ranking(arguments)
            card = await runtime.rivens.ranking(
                page, sort_by, rerolled=feature == "rolled_riven_ranking"
            )
        elif feature == "riven_values":
            card = runtime.riven_values.query(*parse_riven_values(arguments))
        elif feature in FISSURE_FEATURES and legacy_fissure_query:
            # Internal v1 API compatibility only. Public commands accept a mode, not filters.
            try:
                rule = fissure_rule_for_feature(feature, arguments)
            except ValueError as exc:
                raise UserInputError(
                    f"用法：{FISSURE_FEATURES[feature]} [纪元] [任务] [地区]"
                ) from exc
            card = filter_fissure_card(await runtime.world.query(feature), rule)
        elif feature == "fissures":
            card = await runtime.world.query(feature, fissure_mode=parse_fissure_mode(arguments))
        elif feature in FISSURE_FEATURES:
            raise UserInputError(FISSURE_USAGE)
        elif feature in BOUNTY_FEATURES:
            title = next(
                cmd.name for cmd in runtime.control.settings.commands if cmd.feature == feature
            )
            try:
                card = await runtime.world.query(
                    feature, bounty_index=parse_bounty_index(arguments, title)
                )
            except UserInputError as exc:
                card = Card(title=title, source="命令提示", notes=[str(exc)])
        elif feature == "translate":
            text = await asyncio.to_thread(translate_item, arguments)
            return Message(MessageSegment.text(text))
        elif feature == "wiki":
            result = await runtime.wiki.search(parse_wiki_query(arguments))
            return Message(MessageSegment.text(wiki_text(result)))
        elif feature in {"arbitration", "today_arbitration", "efficient_arbitration"}:
            card = runtime.arbitration.query(feature, arguments)
        elif feature == "weekly_report":
            if arguments.strip():
                raise UserInputError("用法：周报")
            service = runtime.weekly_report
            card = await service.query()
            message = await response(card, runtime)
            if card.rotation_expiry is not None and service.now() >= card.rotation_expiry:
                # The screenshot may have begun just before the Monday reset.
                # Re-query once rather than delivering a previous-week image.
                return await response(await service.query(), runtime)
            return message
        elif feature in VENDOR_FEATURES:
            if arguments.strip():
                raise UserInputError(f"用法：{VENDOR_FEATURES[feature]}")
            card = await runtime.vendors.query(feature)
        elif feature == "void_trader":
            if arguments.strip():
                raise UserInputError("用法：奸商")
            card = await runtime.trader.query()
        elif feature == "market":
            card = await runtime.market.query(parse_market_query(arguments))
        elif feature == "trend":
            card = await runtime.trend.query(parse_trend_query(arguments))
        elif feature == "parts":
            card = await runtime.relics.parts(parse_relic_query(arguments, "部件"))
        elif feature == "relic":
            card = await runtime.relics.relic(parse_relic_query(arguments, "遗物"))
        elif feature == "riven_market":
            card = await runtime.riven_market.query(parse_riven_market(arguments))
        else:
            if arguments.strip():
                raise UserInputError("此命令不接受参数。")
            card = await runtime.world.query(feature)
    except WikiChallengeError:
        return Message(MessageSegment.text("Wiki 暂时要求浏览器验证，请稍后重试。"))
    except WikiAuthError:
        return Message(
            MessageSegment.text("Wiki 登录失败，请检查 NoneBot 配置文件中的灰机账号和密码。")
        )
    except WikiGateError as exc:
        if exc.code == "huiji-gate-rate":
            return Message(MessageSegment.text("Wiki 查询过于频繁，请稍后再试。"))
        return Message(
            MessageSegment.text(
                "Wiki 接口拒绝了未登录访问，建议在 NoneBot 配置文件中配置灰机账号密码后重试。"
            )
        )
    except UserInputError as exc:
        return Message(MessageSegment.text(str(exc)))
    except Exception:
        logger.exception("查询 %s 失败", feature)
        return Message(MessageSegment.text("数据源暂时不可用，请稍后重试。"))
    # A complete public edition that was current when rendering began must
    # not be sent as the new week's result if a screenshot crossed the reset.
    if feature in PUBLIC_WEEKLY_FEATURES:
        stamp = utcnow()
        edition = classify(card, stamp)
        message = await response(card, runtime)
        if edition and utcnow() >= edition.expiry:
            try:
                update = await (
                    runtime.vendors.query(feature)
                    if feature in VENDOR_FEATURES
                    else runtime.world.query(feature)
                )
            except Exception:
                logger.warning("本周轮换尚未可用：%s", feature)
                return Message(MessageSegment.text("本周数据暂缺，请稍后重试。"))
            return await response(update, runtime)
        return message
    return await response(card, runtime)
