"""Command routing must respect token boundaries and longest-name precedence."""

import pytest

from nonebot_plugin_aawarframe.commands.control import Control
from nonebot_plugin_aawarframe.commands.help import command_help
from nonebot_plugin_aawarframe.commands.parsing import parse_fissure_mode
from nonebot_plugin_aawarframe.models.errors import UserInputError


class Registry:
    def __init__(self):
        self.values = {}

    def read_setting(self, key, default):
        return self.values.get(key, (default, 0))

    def write_setting(self, key, value, revision):
        current = self.values.get(key, (None, 0))[1]
        if current != revision:
            raise ValueError("revision conflict")
        self.values[key] = (value, revision + 1)
        return revision + 1


def make_control():
    return Control()


def test_command_arguments_require_whitespace_boundary():
    control = make_control()

    assert control.route("/wm 膛线", {"/"}, "user") == ("market", "膛线")
    assert control.route("/wm", {"/"}, "user") == ("market", "")
    assert control.route("/wm\t膛线", {"/"}, "user") == ("market", "膛线")
    assert control.route("/wm膛线", {"/"}, "user") is None
    assert control.route("/帮助abc", {"/"}, "user") is None


def test_overlapping_command_names_keep_longest_match():
    control = make_control()

    assert control.route("/wmr 伯斯顿", {"/"}, "user") == ("riven_market", "伯斯顿")
    assert control.route("/wm 伯斯顿", {"/"}, "user") == ("market", "伯斯顿")


def test_riven_values_command_requires_the_new_name():
    control = make_control()
    assert control.route("/紫卡数值 伯斯顿", {"/"}, "user") == ("riven_values", "伯斯顿")
    assert control.route("/数值 伯斯顿", {"/"}, "user") is None


def test_optional_and_prefixless_commands_keep_existing_behavior():
    control = make_control()
    help_command = next(cmd for cmd in control.settings.commands if cmd.feature == "help")
    help_command.prefix = "optional"
    assert control.route("帮助", {"/"}, "user") == ("help", "")
    assert control.route("/帮助 内容", {"/"}, "user") == ("help", "内容")

    help_command.prefix = "none"
    assert control.route("帮助", {"/"}, "user") == ("help", "")
    assert control.route("/帮助", {"/"}, "user") is None


def test_disabled_longest_command_does_not_fall_through_to_shorter_command():
    control = make_control()
    riven = next(cmd for cmd in control.settings.commands if cmd.feature == "riven_market")
    riven.enabled = False

    assert control.route("/wmr 伯斯顿", {"/"}, "user") is None


@pytest.mark.parametrize(
    ("argument", "mode"),
    [
        ("", "all"),
        ("全部", "all"),
        ("总览", "all"),
        (" ALL ", "all"),
        ("普通", "normal"),
        ("常规", "normal"),
        (" Normal ", "normal"),
        ("钢铁", "steel"),
        ("钢铁之路", "steel"),
        (" STEEL ", "steel"),
        ("SP", "steel"),
        ("九重天", "railjack"),
        ("风暴", "railjack"),
        ("虚空风暴", "railjack"),
        (" RailJack ", "railjack"),
        ("RJ", "railjack"),
    ],
)
def test_unified_fissure_routes_and_modes(argument, mode):
    control = make_control()
    feature, args = control.route("/裂缝 " + argument, {"/"}, "user")
    assert feature == "fissures" and parse_fissure_mode(args) == mode


def test_removed_query_commands_steel_path_and_subscriptions():
    control = make_control()
    for text in ("/钢铁裂缝", "/九重天", "/钢铁裂缝 生存", "/九重天 古纪"):
        assert control.route(text, {"/"}, "user") is None
    assert control.route("/钢精", {"/"}, "user") == ("steel_path", "")
    assert control.route("/订阅 钢铁裂缝 生存", {"/"}, "user") == (
        "subscribe",
        "钢铁裂缝 生存",
    )
    assert control.route("/订阅 九重天", {"/"}, "user") == ("subscribe", "九重天")
    for text in ("普通 钢铁", "古纪 生存", "other"):
        with pytest.raises(UserInputError, match="用法：裂缝"):
            parse_fissure_mode(text)


def test_help_uses_customized_fissure_command_name_and_preserves_other_commands():
    control = make_control()
    command = next(item for item in control.settings.commands if item.feature == "fissures")
    command.name = "裂隙"
    names = command_help(control.settings.commands, "").command_names
    assert "裂隙" in names and "钢精" in names
    assert not any(name.startswith("裂隙 ") for name in names)
    assert "钢铁裂缝" not in names and "九重天" not in names


def test_control_has_only_defaults_and_no_management_operations():
    control = Control()
    assert control.group_enabled("bot", "qq-group:previously-disabled") is True
    assert control.permits_feature("help", "any-user", "qq-group:any-group")
    assert not control.permits_feature("not-a-command", "any-user")
    for name in ("update", "update_async", "set_group", "set_groups", "observe_group"):
        assert not hasattr(control, name)
    assert all(command.enabled for command in control.settings.commands)
    assert all(not any(command.acl.model_dump().values()) for command in control.settings.commands)


@pytest.mark.parametrize("prefix", ["", "/"])
def test_new_consolidated_query_routes_only(prefix):
    control = Control()
    starts = {prefix}
    for old in (
        "信条兑换",
        "信条武器",
        "终幕兑换",
        "终幕武器",
        "言录使商店",
        "今日仲裁",
        "高效仲裁",
        "zk",
        "zk已洗",
    ):
        assert control.route(prefix + old, starts, "u") is None
        assert control.route(prefix + old + " 参数", starts, "u") is None
    for text, expected in (
        ("信条", ("tenet_exchange", "")),
        ("终幕", ("coda_exchange", "")),
        ("言录使", ("acrithis_shop", "")),
        ("仲裁", ("arbitration", "")),
        ("仲裁 今日", ("arbitration", "今日")),
        ("仲裁 高效", ("arbitration", "高效")),
        ("订阅 仲裁", ("subscribe", "仲裁")),
        ("紫卡排行 已洗 2 热度", ("riven_ranking", "已洗 2 热度")),
        ("帮助 裂缝", ("help", "裂缝")),
    ):
        assert control.route(prefix + text, starts, "u") == expected
    assert control.route("仲裁 今日", {"/"}, "u") is None
    assert control.route("/仲裁 今日", {""}, "u") is None
