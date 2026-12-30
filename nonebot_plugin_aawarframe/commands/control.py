"""Default command catalogue and recognition, independent of any management UI.

Persisted WebUI command, ACL and group settings are intentionally not read or
rewritten. All built-in commands/groups use their published defaults.
"""

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ACL(BaseModel):
    """Default permission policy used by the internal message boundary."""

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


class Settings(BaseModel):
    acl: ACL = Field(default_factory=ACL)
    commands: list[Command]


DEFAULT_COMMANDS = [
    ("帮助", set(), "help"),
    ("平原", set(), "plains"),
    ("突击", set(), "sortie"),
    ("奸商", set(), "void_trader"),
    ("周报", {"每周周报"}, "weekly_report"),
    ("信条兑换", {"信条武器"}, "tenet_exchange"),
    ("终幕兑换", {"终幕武器"}, "coda_exchange"),
    ("言录使商店", {"言录使"}, "acrithis_shop"),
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
    ("今日仲裁", set(), "today_arbitration"),
    ("高效仲裁", set(), "efficient_arbitration"),
    ("wm", set(), "market"),
    ("趋势", set(), "trend"),
    ("部件", set(), "parts"),
    ("遗物", set(), "relic"),
    ("wmr", set(), "riven_market"),
    ("词条", set(), "riven_attributes"),
    ("wk", set(), "wiki"),
    ("翻译", set(), "translate"),
    ("zk", set(), "riven_ranking"),
    ("zk已洗", set(), "rolled_riven_ranking"),
    ("紫卡数值", set(), "riven_values"),
    ("分析", set(), "riven_analysis"),
    ("订阅", set(), "subscribe"),
    ("我的订阅", set(), "list_subscriptions"),
    ("取消订阅", set(), "unsubscribe"),
]


class Control:
    """In-memory defaults only; no editor, database or group-discovery side effects."""

    def __init__(self):
        self.settings = Settings(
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

    def group_enabled(self, bot_id, group_id):
        # The removed WebUI group switch is not an authorization source anymore.
        return True

    def permits_feature(self, feature, user, group=None):
        command = next((item for item in self.settings.commands if item.feature == feature), None)
        return bool(
            command
            and command.enabled
            and self.settings.acl.permits(user, group)
            and command.acl.permits(user, group)
        )

    def route(self, text, starts, user, group=None):
        # Match the longest complete token before applying boundary permissions.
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
        _, command, args = max(matches, key=lambda item: item[0])
        if not self.permits_feature(command.feature, user, group):
            return None
        return command.feature, args
