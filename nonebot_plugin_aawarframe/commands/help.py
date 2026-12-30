"""The public command directory and its parameter guides share current command names."""

from collections.abc import Sequence
from typing import Protocol

from ..models.common import Card, Section
from ..models.errors import UserInputError
from ..services.bounties import BOUNTY_FEATURES
from .parsing import FISSURE_MODE_ARGUMENTS


class NamedCommand(Protocol):
    feature: str
    name: str


# Arguments are examples of the actual public syntax, never independent route names.
# Features without arguments need only their configured invocation.
_GUIDES: dict[str, tuple[tuple[str, str], ...]] = {
    "help": (("", "查看指令列表"), ("指令名", "查看该指令的用法和参数")),
    "fissures": tuple(
        (argument, meaning)
        for argument, meaning in zip(
            FISSURE_MODE_ARGUMENTS.values(),
            ("全部裂缝", "普通裂缝", "钢铁裂缝", "九重天风暴"),
            strict=True,
        )
    ),
    "arbitration": (
        ("", "当前与下一场"),
        ("今日", "北京时间今天的排期"),
        ("高效", "接下来的 S 级场次"),
        ("生存", "按任务类型筛选，也可填防御、中断等"),
    ),
    "riven_ranking": (
        ("", "未洗紫卡中位价排行"),
        ("已洗", "已洗紫卡中位价排行"),
        ("2 热度", "第 2 页，按热度排序"),
        ("已洗 2 热度", "已洗排行第 2 页，按热度排序"),
        ("伯斯顿", "指定武器的本周成交统计"),
    ),
    **dict.fromkeys(BOUNTY_FEATURES, (("", "查看区域赏金概览"), ("1", "查看对应编号的赏金"))),
    **dict.fromkeys(
        ("market", "trend"),
        (
            ("膛线", "按物品名查询"),
            ("满级膛线", "查询满级物品"),
            ("膛线 --rank 5", "指定等级；子类型使用 --subtype 子类型"),
        ),
    ),
    "parts": (("阿利乌双枪p 枪机", "查看掉落此部件的遗物"),),
    "relic": (("古纪A1", "查看遗物的奖励和价格"),),
    "riven_market": (
        ("伯斯顿", "查看指定武器的紫卡挂单"),
        ("伯斯顿 多重射击 负任意", "可选最多三个正面词条和一个负面条件，如负变焦"),
    ),
    "wiki": (("伯斯顿", "按关键词查询 Wiki"),),
    "translate": (("魔导修复", "中译英"), ("MagusRepair", "英译中")),
    "riven_values": (("伯斯顿", "默认 3+1"), ("伯斯顿 2+1", "支持 2+0、2+1、3+0、3+1")),
    "riven_analysis": (("", "附上或引用一张紫卡图片"), ("满级", "可指定满级或 0级 至 8级")),
    "subscribe": (
        ("夜灵", "夜灵平野黑夜提醒"),
        ("裂缝 生存", "普通裂缝，可组合地区、任务和纪元"),
        ("钢铁裂缝 塞德娜 生存", "钢铁裂缝"),
        ("九重天 古纪", "九重天风暴"),
        ("仲裁", "仲裁提醒"),
        ("扎里曼", "地区赏金，也支持圣所、1999"),
        ("阿耶", "阿耶赏金"),
        ("wm 用户ID", "市场用户动态"),
        ("wmr 伯斯顿 多重射击 100", "紫卡挂单，末尾为价格上限"),
    ),
    "unsubscribe": (("1", "按「我的订阅」中的编号取消"),),
}


def directory_hint(help_name: str) -> str:
    return f"发送 {help_name} 指令名，查看用法和参数"


def command_help(commands: Sequence[NamedCommand], argument: str) -> Card:
    """Build the directory or one primary command's guide, without invoking the command."""
    help_name = next(c.name for c in commands if c.feature == "help")
    if not (target := argument.strip()):
        return Card(
            title=help_name,
            source="命令列表",
            command_names=[c.name for c in commands],
            command_hint=directory_hint(help_name),
        )
    command = next((c for c in commands if c.name == target), None)
    if command is None:
        raise UserInputError(f"未找到这个主指令。发送 {help_name} 查看指令列表。")
    guide = _GUIDES.get(command.feature, (("", ""),))
    rows = [
        [f"{command.name} {arg}".strip(), detail] if detail else [command.name]
        for arg, detail in guide
    ]
    return Card(
        title=f"{command.name} · 用法",
        source="指令帮助",
        sections=[Section(title="", rows=rows)],
    )
