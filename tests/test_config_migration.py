from pathlib import Path

from nonebot_plugin_aawarframe.config import RuntimeConfig, load_runtime_config


class SettingsRegistry:
    def __init__(self):
        self.values = {}

    def read_setting(self, key, default):
        value = self.values.get(key)
        return (value[0], value[1]) if value else (default, 0)

    def write_setting(self, key, value, revision):
        current = self.values.get(key, (None, 0))[1]
        if current != revision:
            raise ValueError("配置已修改，请刷新后重试")
        self.values[key] = (value, revision + 1)
        return revision + 1


def test_fresh_install_initializes_defaults_without_environment_migration(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    registry = SettingsRegistry()
    config = load_runtime_config(registry)
    assert config == RuntimeConfig()
    assert config.aawarframe_cache_dir == Path("data/aawarframe")
    assert config.aawarframe_admin_port == 8443
    assert registry.values["app_config"][0] == config.persisted()


def test_runtime_config_restores_persisted_webui_settings():
    registry = SettingsRegistry()
    initial = RuntimeConfig(aawarframe_http_timeout=24)
    registry.write_setting("app_config", initial.persisted(), 0)
    restored = load_runtime_config(registry)
    assert restored.aawarframe_http_timeout == 24
    assert restored.aawarframe_admin_port == 8443
