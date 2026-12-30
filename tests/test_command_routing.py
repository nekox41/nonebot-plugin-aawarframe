"""Command routing must respect token boundaries and longest-name precedence."""

import pytest

from nonebot_plugin_aawarframe.admin.control import Control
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
    return Control(Registry())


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


def test_riven_values_upgrade_preserves_other_command_settings():
    registry = Registry()
    previous = Control(registry).settings.model_dump()
    command = next(item for item in previous["commands"] if item["feature"] == "riven_values")
    command.update(name="数值", aliases=["数值", "词条范围"], prefix="optional")
    registry.values["control"] = (previous, 4)
    registry.values["command_scheme"] = (2, 2)

    control = Control(registry)
    assert control.route("紫卡数值 伯斯顿", {"/"}, "user") == ("riven_values", "伯斯顿")
    assert control.route("数值 伯斯顿", {"/"}, "user") is None
    assert control.route("词条范围 伯斯顿", {"/"}, "user") == ("riven_values", "伯斯顿")
    assert registry.values["command_scheme"] == (5, 3)
    assert Control(registry).revision == 5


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


def _previous_fissure_settings(registry):
    raw = Control(registry).settings.model_dump()
    normal = next(item for item in raw["commands"] if item["feature"] == "fissures")
    normal.update(name="裂隙", aliases=["裂缝"], prefix="optional")
    normal["acl"] = {
        "allow_users": ["alice", "bob"],
        "allow_groups": ["qq-group:group"],
        "deny_users": ["denied"],
        "deny_groups": [],
    }
    modes = [
        {**normal, "feature": "steel_fissures", "name": "钢铁裂缝", "aliases": ["钢裂"]},
        {**normal, "feature": "railjack_fissures", "name": "九重天", "aliases": ["虚空风暴"]},
    ]
    raw["commands"].extend(modes)
    registry.values["control"] = (raw, 8)
    registry.values["command_scheme"] = (3, 4)
    return normal, modes


def test_equal_legacy_fissure_acl_retains_aliases_without_widening():
    registry = Registry()
    normal, modes = _previous_fissure_settings(registry)
    modes[0]["acl"] = {**normal["acl"], "allow_users": ["bob", "alice"]}
    control = Control(registry)
    assert control.route("裂隙 钢铁", {"/"}, "alice") == ("fissures", "钢铁")
    assert control.route("裂缝", {"/"}, "outsider", "qq-group:group") == ("fissures", "")
    assert control.route("裂缝", {"/"}, "denied", "qq-group:group") is None
    assert control.route("裂缝", {"/"}, "outsider") is None
    assert control.route("钢裂", {"/"}, "alice") is None
    assert control.route("虚空风暴", {"/"}, "alice") is None
    assert registry.values["command_scheme"] == (5, 5)
    assert control.revision == Control(registry).revision == 9


@pytest.mark.parametrize("difference", ["disabled", "acl"])
def test_different_legacy_fissure_permissions_never_expand_access(difference):
    registry = Registry()
    normal, modes = _previous_fissure_settings(registry)
    if difference == "disabled":
        modes[0]["enabled"] = False
    else:
        modes[0]["acl"] = {**normal["acl"], "deny_users": ["alice"]}
    control = Control(registry)
    assert not control.permits_feature("fissures", "alice")
    assert control.route("裂缝", {"/"}, "alice") is None
    assert control.route("/钢精", {"/"}, "alice") == ("steel_path", "")
    assert control.route("/订阅 九重天", {"/"}, "alice") == ("subscribe", "九重天")
    assert Control(registry).revision == control.revision
    raw = control.settings.model_dump()
    command = next(item for item in raw["commands"] if item["feature"] == "fissures")
    assert command["acl"] == normal["acl"]
    command["enabled"] = True
    control.update(raw, control.revision)
    assert control.route("裂缝", {"/"}, "alice") == ("fissures", "")
    assert control.route("裂缝", {"/"}, "outsider") is None


def test_help_uses_customized_fissure_command_name_and_preserves_other_commands():
    control = make_control()
    command = next(item for item in control.settings.commands if item.feature == "fissures")
    command.name = "裂隙"
    names = command_help(control.settings.commands, "").command_names
    assert "裂隙" in names and "钢精" in names
    assert not any(name.startswith("裂隙 ") for name in names)
    assert "钢铁裂缝" not in names and "九重天" not in names


RENAMED = {
    "tenet_exchange": ("信条兑换", ["信条武器"], "信条"),
    "coda_exchange": ("终幕兑换", ["终幕武器"], "终幕"),
    "acrithis_shop": ("言录使商店", ["言录使"], "言录使"),
    "riven_ranking": ("zk", [], "紫卡排行"),
}
OLD_MODES = (
    ("arbitration", "today_arbitration", "今日仲裁"),
    ("arbitration", "efficient_arbitration", "高效仲裁"),
    ("riven_ranking", "rolled_riven_ranking", "zk已洗"),
)


def version_four(registry):
    raw = make_control().settings.model_dump()
    by_feature = {item["feature"]: item for item in raw["commands"]}
    for feature, (old, aliases, _) in RENAMED.items():
        by_feature[feature].update(name=old, aliases=list(aliases))
    for owner, feature, name in OLD_MODES:
        raw["commands"].append(
            {**by_feature[owner], "feature": feature, "name": name, "aliases": []}
        )
    registry.values["control"] = (raw, 7)
    registry.values["command_scheme"] = (4, 4)
    return by_feature, raw


@pytest.mark.parametrize("upgrade", [True, False])
def test_only_new_query_routes_survive_and_subscriptions_are_unchanged(upgrade):
    registry = Registry()
    if upgrade:
        version_four(registry)
    control = Control(registry)
    for feature, (old, _, new) in RENAMED.items():
        assert control.route("/" + new, {"/"}, "u") == (feature, "")
        assert control.route("/" + old, {"/"}, "u") is None
    for _, _, retired in OLD_MODES:
        assert control.route("/" + retired, {"/"}, "u") is None
    for retired in ["信条武器", "终幕武器"]:
        assert control.route("/" + retired, {"/"}, "u") is None
    for query, expected in (
        ("仲裁 今日", ("arbitration", "今日")),
        ("仲裁 高效", ("arbitration", "高效")),
        ("订阅 仲裁", ("subscribe", "仲裁")),
        ("紫卡排行 已洗 2 热度", ("riven_ranking", "已洗 2 热度")),
    ):
        assert control.route("/" + query, {"/"}, "u") == expected
    assert Control(registry).revision == control.revision


@pytest.mark.parametrize(
    "field,value", [("acl", {"allow_users": ["a"]}), ("enabled", False), ("prefix", "none")]
)
def test_mode_acl_migration_fails_closed_without_disabling_unrelated_features(field, value):
    registry = Registry()
    _, raw = version_four(registry)
    for item in raw["commands"]:
        if item["feature"] in {"today_arbitration", "rolled_riven_ranking"}:
            item[field] = value
    control = Control(registry)
    for owner in ["riven_ranking", "arbitration"]:
        assert not control.permits_feature(owner, "other")
    assert control.permits_feature("subscribe", "other") and control.permits_feature(
        "tenet_exchange", "other"
    )


def test_command_renames_do_not_steal_custom_names_or_reset_acl():
    registry = Registry()
    by_feature, _ = version_four(registry)
    by_feature["help"]["aliases"] = ["信条"]
    by_feature["tenet_exchange"].update(
        aliases=["私用兑换", "信条兑换"], acl={"allow_users": ["a"]}, prefix="optional"
    )
    control = Control(registry)
    assert control.route("/信条", {"/"}, "b") == ("help", "")
    assert control.route("信条2", {"/"}, "a") == ("tenet_exchange", "")
    assert control.route("私用兑换", {"/"}, "b") is None
    assert control.route("私用兑换", {"/"}, "a") == ("tenet_exchange", "")
    assert control.route("信条兑换", {"/"}, "a") is None
