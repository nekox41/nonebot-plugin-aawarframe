import json
from pathlib import Path

from nonebot_plugin_aawarframe.config import Config, RuntimeConfig, load_runtime_config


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


def test_legacy_config_is_imported_once_without_authentication_secrets(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    registry = SettingsRegistry()
    legacy = Config(
        aawarframe_cache_dir=tmp_path / "custom-data",
        aawarframe_http_timeout=21,
        aawarframe_riven_passive=True,
    )

    migrated = load_runtime_config(registry, legacy)

    assert migrated.aawarframe_cache_dir == (tmp_path / "custom-data").resolve()
    assert migrated.aawarframe_http_timeout == 21
    assert migrated.aawarframe_riven_passive is True
    stored_path = json.loads(Path("data/aawarframe/bootstrap.json").read_text())["data_dir"]
    assert (Path(stored_path) if Path(stored_path).is_absolute() else Path.cwd() / stored_path).resolve() == (
        tmp_path / "custom-data"
    ).resolve()

    assert not (tmp_path / "custom-data" / "admin" / "password").exists()

    # Later environment values must not overwrite the persisted WebUI configuration.
    changed_environment = Config(aawarframe_http_timeout=55)
    restored = load_runtime_config(registry, changed_environment)
    assert restored.aawarframe_http_timeout == 21
    assert restored.aawarframe_cache_dir == (tmp_path / "custom-data").resolve()


def test_runtime_config_validates_persisted_values():
    config = RuntimeConfig.model_validate({"aawarframe_http_timeout": 18})
    assert config.aawarframe_http_timeout == 18
    fresh = RuntimeConfig()


def test_relative_data_directory_pointer_survives_deployment_move(tmp_path, monkeypatch):
    from nonebot_plugin_aawarframe.config import resolve_data_dir

    old_root = tmp_path / "old-root"
    old_root.mkdir()
    monkeypatch.chdir(old_root)
    original = resolve_data_dir(Path("custom-data"))
    (original / "sentinel.txt").write_text("preserve", encoding="utf-8")

    monkeypatch.chdir(tmp_path)
    new_root = tmp_path / "new-root"
    old_root.rename(new_root)
    monkeypatch.chdir(new_root)

    restored = resolve_data_dir(Path("data/aawarframe"))
    assert restored == (new_root / "custom-data").resolve()
    assert (restored / "sentinel.txt").read_text(encoding="utf-8") == "preserve"


def test_fresh_install_initializes_defaults_without_secrets(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    registry = SettingsRegistry()

    settings = load_runtime_config(registry, Config())

    assert settings.aawarframe_cache_dir == (tmp_path / "data" / "aawarframe").resolve()
    assert settings.aawarframe_cache_dir.is_dir()
    assert Path("data/aawarframe/bootstrap.json").is_file()
    assert not (settings.aawarframe_cache_dir / "admin" / "password").exists()


def test_upgrade_migrates_legacy_proxy_and_enforces_fixed_cache_policy(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    registry = SettingsRegistry()
    registry.values["app_config"] = ({
        "aawarframe_cache_dir": str(tmp_path / "data"),
        "aawarframe_worldstate_proxy": "http://proxy.example:8080",
        "aawarframe_http_timeout": 12,
        "aawarframe_worldstate_ttl": 45,
        "aawarframe_market_ttl": 30,
    }, 1)

    migrated = load_runtime_config(registry, Config())

    assert str(migrated.aawarframe_network_proxy) == "http://proxy.example:8080/"
    assert migrated.aawarframe_http_timeout == 30
    assert migrated.aawarframe_worldstate_ttl == 300
    assert migrated.aawarframe_market_ttl == 60
    stored = registry.values["app_config"][0]
    assert "aawarframe_worldstate_proxy" not in stored
    assert stored["aawarframe_network_proxy"] == "http://proxy.example:8080/"

    # 新策略版本下，后续用户主动调整的超时不会在每次重启时被重置。
    stored["aawarframe_http_timeout"] = 24
    registry.values["app_config"] = (stored, 2)
    restored = load_runtime_config(registry, Config())
    assert restored.aawarframe_http_timeout == 24
