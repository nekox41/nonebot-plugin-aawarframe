"""Command routing must respect token boundaries and longest-name precedence."""

from nonebot_plugin_aawarframe.admin.control import Control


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
    assert registry.values["command_scheme"] == (3, 3)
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
