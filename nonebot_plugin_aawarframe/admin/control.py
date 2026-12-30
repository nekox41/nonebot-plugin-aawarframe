# Desc: 保存管理配置并执行即时生效的命令路由和黑白名单规则。
# Date: 2026-11-15
# Author: Aameow

import asyncio
import logging
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..grq import GameResourceQuery

logger = logging.getLogger(__name__)


class ACL(BaseModel):
    model_config = ConfigDict(extra="forbid")
    allow_users: list[str] = Field(default_factory=list, max_length=10000)
    allow_groups: list[str] = Field(default_factory=list, max_length=10000)
    deny_users: list[str] = Field(default_factory=list, max_length=10000)
    deny_groups: list[str] = Field(default_factory=list, max_length=10000)

    @model_validator(mode="after")
    def validate_ids(self):
        for values in (self.allow_users, self.allow_groups, self.deny_users, self.deny_groups):
            if any(
                not re.fullmatch(r"(?:qq-(?:group|channel):)?[A-Za-z0-9_-]{1,160}", v)
                for v in values
            ):
                raise ValueError("用户和群组标识必须是数字或 QQ 官方 OpenID")
        return self

    def permits(self, user: str, group: str | None):
        if user in self.deny_users or (group and group in self.deny_groups):
            return False
        return not (self.allow_users or self.allow_groups) or (
            user in self.allow_users or bool(group and group in self.allow_groups)
        )


class Command(BaseModel):
    model_config = ConfigDict(extra="forbid")
    feature: str
    name: str = Field(min_length=1, max_length=40)
    aliases: list[str] = Field(default_factory=list, max_length=20)
    enabled: bool = True
    prefix: Literal["nonebot", "none", "optional"] = "nonebot"
    acl: ACL = Field(default_factory=ACL)

    @model_validator(mode="after")
    def validate_names(self):
        for name in [self.name, *self.aliases]:
            if not name or len(name) > 40 or any(c.isspace() or ord(c) < 32 for c in name):
                raise ValueError("命令不能包含空白，最长 40 字")
        return self


class Options(BaseModel):
    model_config = ConfigDict(extra="forbid")
    http_timeout: float = Field(default=30, gt=0, le=60)


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    acl: ACL = Field(default_factory=ACL)
    options: Options = Field(default_factory=Options)
    commands: list[Command]

    @model_validator(mode="after")
    def unique_names(self):
        features, names = set(), {}
        for cmd in self.commands:
            if cmd.feature in features:
                raise ValueError("功能不能重复")
            features.add(cmd.feature)
            for name in [cmd.name, *cmd.aliases]:
                if name in names and names[name] != cmd.feature:
                    raise ValueError("命令冲突：" + name)
                names[name] = cmd.feature
        if features != {f for _, _, f in DEFAULT_COMMANDS}:
            raise ValueError("不能添加或删除功能，请使用启用开关")
        return self


DEFAULT_COMMANDS = [
    ("帮助", set(), "help"),
    ("平原", set(), "plains"),
    ("突击", set(), "sortie"),
    ("奸商", set(), "void_trader"),
    ("周报", {"每周周报"}, "weekly_report"),
    ("信条", set(), "tenet_exchange"),
    ("终幕", set(), "coda_exchange"),
    ("言录使", set(), "acrithis_shop"),
    ("入侵", set(), "invasions"),
    ("执刑官", set(), "archon"),
    ("时光", set(), "temporal"),
    ("深层", set(), "deep"),
    ("裂缝", set(), "fissures"),
    ("氏族", set(), "clan"),
    ("电波", set(), "nightwave"),
    ("日历", set(), "calendar"),
    ("钢精", set(), "steel_path"),
    ("回廊", set(), "circuit"),
    ("灵化", set(), "incarnons"),
    ("赏金", set(), "bounty_summary"),
    ("地球", set(), "bounties"),
    ("金星", set(), "venus_bounties"),
    ("火卫二", set(), "deimos_bounties"),
    ("圣所", set(), "sanctum_bounties"),
    ("扎里曼", set(), "zariman_bounties"),
    ("1999", set(), "hex_bounties"),
    ("仲裁", set(), "arbitration"),
    ("wm", set(), "market"),
    ("趋势", set(), "trend"),
    ("部件", set(), "parts"),
    ("遗物", set(), "relic"),
    ("wmr", set(), "riven_market"),
    ("词条", set(), "riven_attributes"),
    ("wk", set(), "wiki"),
    ("翻译", set(), "translate"),
    ("紫卡排行", set(), "riven_ranking"),
    ("紫卡数值", set(), "riven_values"),
    ("分析", set(), "riven_analysis"),
    ("订阅", set(), "subscribe"),
    ("我的订阅", set(), "list_subscriptions"),
    ("取消订阅", set(), "unsubscribe"),
]


class Control:
    def __init__(self, registry: GameResourceQuery, options=None):
        self.registry = registry
        self.groups, self.groups_revision = registry.read_setting("qq_groups", {})
        default = Settings(
            commands=[
                Command(
                    feature=f,
                    name=n,
                    aliases=sorted(a),
                    prefix="optional" if f == "translate" else "nonebot",
                )
                for n, a, f in DEFAULT_COMMANDS
            ]
        )
        if options:
            default.options = Options(**options)
        raw, self.revision = registry.read_setting("control", default.model_dump())
        raw = dict(raw)
        options = dict(raw.get("options", {}))
        for key in ("worldstate_ttl", "market_ttl", "wiki_ttl", "wiki_interval"):
            options.pop(key, None)
        options["http_timeout"] = options.get("http_timeout", 30)
        raw["options"] = options
        scheme, revision = registry.read_setting("command_scheme", 0)
        if scheme < 4:
            self._merge_command_access(
                raw["commands"], "fissures", {"steel_fissures", "railjack_fissures"}
            )
        if scheme < 5:
            for feature, variants in (
                ("arbitration", {"today_arbitration", "efficient_arbitration"}),
                ("riven_ranking", {"rolled_riven_ranking"}),
            ):
                self._merge_command_access(raw["commands"], feature, variants)
        features = {cmd.feature for cmd in default.commands}
        raw["commands"] = [item for item in raw["commands"] if item["feature"] in features]
        known = {item["feature"] for item in raw["commands"]}
        occupied = {
            name for item in raw["commands"] for name in [item["name"], *item.get("aliases", [])]
        }
        for cmd in default.commands:
            if cmd.feature in known:
                continue
            if cmd.feature == "translate" and cmd.name in occupied:
                name = "物品翻译"
                suffix = 2
                while name in occupied:
                    name = f"物品翻译{suffix}"
                    suffix += 1
                cmd = cmd.model_copy(update={"name": name})
            if cmd.feature in {"tenet_exchange", "coda_exchange", "acrithis_shop", "weekly_report"}:
                name, suffix = cmd.name, 1
                while name in occupied:
                    suffix += 1
                    name = f"{cmd.name}{suffix}"
                cmd = cmd.model_copy(
                    update={
                        "name": name,
                        "aliases": [a for a in cmd.aliases if a not in occupied and a != name],
                    }
                )
            occupied.update([cmd.name, *cmd.aliases])
            raw["commands"].append(cmd.model_dump())
        if scheme < 2:
            names = {cmd.feature: cmd.name for cmd in default.commands}
            for item in raw["commands"]:
                feature = item["feature"]
                aliases = (
                    item.get("aliases", [])
                    if feature
                    in {"tenet_exchange", "coda_exchange", "acrithis_shop", "weekly_report"}
                    else []
                )
                item.update(name=names[feature], aliases=aliases)
        elif scheme == 2:
            self._migrate_riven_values_name(raw["commands"])
        if scheme < 5:
            self._retire_query_names(raw["commands"])
        self.settings = Settings.model_validate(raw)
        if scheme < 5:
            self.revision = registry.write_setting(
                "control", self.settings.model_dump(), self.revision
            )
            registry.write_setting("command_scheme", 5, revision)
        self.apply = None
        self._compile()

    @staticmethod
    def _merge_command_access(commands: list[dict], feature: str, variants: set[str]) -> None:
        """Do not grant a combined command access that an old mode did not have."""
        modes = {feature, *variants}
        previous = {item["feature"]: item for item in commands if item["feature"] in modes}
        if variants.isdisjoint(previous):
            return
        normal = previous.get(feature)
        if normal is None:
            name = next(name for name, _, key in DEFAULT_COMMANDS if key == feature)
            normal = Command(feature=feature, name=name, enabled=False).model_dump()
            commands.append(normal)

        def signature(item):
            acl = ACL.model_validate(item.get("acl", {}))
            return (
                item.get("enabled", True),
                item.get("prefix", "nonebot"),
                {key: frozenset(values) for key, values in acl.model_dump().items()},
            )

        if previous.keys() != modes or any(
            signature(item) != signature(normal) for item in previous.values()
        ):
            normal["enabled"] = False
            logger.warning(
                "旧命令的权限、前缀或开关不同，已停用统一命令 %s；请核对后启用。", feature
            )

    @staticmethod
    def _retire_query_names(commands: list[dict]) -> None:
        """Remove retired defaults without stealing another feature's custom name."""
        retired = {
            "信条兑换",
            "信条武器",
            "终幕兑换",
            "终幕武器",
            "言录使商店",
            "今日仲裁",
            "高效仲裁",
            "zk",
            "zk已洗",
        }
        defaults = {key: name for name, _, key in DEFAULT_COMMANDS}
        for item in commands:
            item["aliases"] = [a for a in item.get("aliases", []) if a not in retired]
        for item in commands:
            if item["name"] in retired:
                occupied = {
                    n
                    for other in commands
                    if other is not item
                    for n in (other["name"], *other["aliases"])
                }
                base = defaults[item["feature"]]
                name, suffix = base, 1
                while name in occupied:
                    suffix += 1
                    name = f"{base}{suffix}"
                item["name"] = name
            item["aliases"] = [a for a in item["aliases"] if a != item["name"]]

    @staticmethod
    def _migrate_riven_values_name(commands):
        command = next(item for item in commands if item["feature"] == "riven_values")
        aliases = [alias for alias in command.get("aliases", []) if alias != "数值"]
        if command["name"] == "数值":
            occupied = {
                name
                for item in commands
                if item is not command
                for name in [item["name"], *item.get("aliases", [])]
            }
            name = "紫卡数值"
            suffix = 2
            while name in occupied:
                name = f"紫卡数值{suffix}"
                suffix += 1
            command["name"] = name
        command["aliases"] = [alias for alias in aliases if alias != command["name"]]

    def observe_group(self, bot_id, group_id):
        if not group_id or not group_id.startswith(("qq-group:", "qq-channel:")):
            return
        key = f"{bot_id}/{group_id}"
        if key not in self.groups:
            self.set_group(bot_id, group_id, True)

    def group_enabled(self, bot_id, group_id):
        return self.groups.get(f"{bot_id}/{group_id}", True)

    def permits_feature(self, feature, user, group=None):
        command = next(
            (item for item in self.settings.commands if item.feature == feature),
            None,
        )
        return bool(
            command
            and command.enabled
            and self.settings.acl.permits(user, group)
            and command.acl.permits(user, group)
        )

    def set_groups(self, updates):
        if not updates:
            return self.groups_revision
        updated = dict(self.groups)
        for (bot_id, group_id), enabled in updates.items():
            updated[f"{bot_id}/{group_id}"] = bool(enabled)
        revision = self.registry.write_setting("qq_groups", updated, self.groups_revision)
        self.groups = updated
        self.groups_revision = revision
        return revision

    def set_group(self, bot_id, group_id, enabled):
        return self.set_groups({(bot_id, group_id): enabled})

    def _compile(self):
        self.routes = tuple(
            sorted(
                (
                    (name, cmd)
                    for cmd in self.settings.commands
                    for name in {cmd.name, *cmd.aliases}
                ),
                key=lambda pair: (-len(pair[0]), pair[0]),
            )
        )

    def update(self, raw, revision):
        settings = Settings.model_validate(raw)
        self.revision = self.registry.write_setting("control", settings.model_dump(), revision)
        self.settings = settings
        self._compile()
        if self.apply:
            self.apply(settings.options)
        return self.revision

    async def update_async(self, raw, revision):
        settings = Settings.model_validate(raw)
        self.revision = await asyncio.to_thread(
            self.registry.write_setting, "control", settings.model_dump(), revision
        )
        self.settings = settings
        self._compile()
        if self.apply:
            self.apply(settings.options)
        return self.revision

    def route(self, text, starts, user, group=None):
        # 先识别最长命令，再判断开关和名单；被停用的长命令不会误触发短命令。
        matches = []
        for name, command in self.routes:
            prefixes = starts if command.prefix == "nonebot" else {""}
            if command.prefix == "optional":
                prefixes = {*starts, ""}
            for prefix in prefixes:
                token = prefix + name
                if text.startswith(token):
                    remainder = text[len(token) :]
                    if remainder and not remainder[0].isspace():
                        continue
                    matches.append((len(token), command, remainder.strip()))
        if not matches:
            return None
        _, command, args = max(matches, key=lambda m: m[0])
        if (
            not command.enabled
            or not self.settings.acl.permits(user, group)
            or not command.acl.permits(user, group)
        ):
            return None
        return command.feature, args
