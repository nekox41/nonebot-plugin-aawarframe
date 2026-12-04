import json
from pathlib import Path

from pydantic import SecretStr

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


def test_legacy_config_is_imported_once_and_secret_is_not_persisted(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    registry = SettingsRegistry()
    legacy = Config(
        aawarframe_cache_dir=tmp_path / "custom-data",
        aawarframe_http_timeout=21,
        aawarframe_riven_passive=True,
        aawarframe_admin_password=SecretStr("legacy-admin-password-123"),
    )

    import nonebot_plugin_aawarframe.config as config_module
    resolve_data_dir = config_module.resolve_data_dir
    password_file = tmp_path / "custom-data" / "admin" / "password"

    def verify_password_precedes_pointer(path):
        assert password_file.read_text().strip() == "legacy-admin-password-123"
        return resolve_data_dir(path)

    monkeypatch.setattr(config_module, "resolve_data_dir", verify_password_precedes_pointer)
    migrated = load_runtime_config(registry, legacy)

    assert migrated.aawarframe_cache_dir == (tmp_path / "custom-data").resolve()
    assert migrated.aawarframe_http_timeout == 21
    assert migrated.aawarframe_riven_passive is True
    assert migrated.aawarframe_admin_enabled is True
    assert "aawarframe_admin_password" not in registry.values["app_config"][0]
    stored_path = json.loads(Path("data/aawarframe/bootstrap.json").read_text())["data_dir"]
    assert (Path(stored_path) if Path(stored_path).is_absolute() else Path.cwd() / stored_path).resolve() == (
        tmp_path / "custom-data"
    ).resolve()

    password_file = tmp_path / "custom-data" / "admin" / "password"
    assert password_file.read_text().strip() == "legacy-admin-password-123"

    # Later environment values must not overwrite the persisted WebUI configuration.
    changed_environment = Config(aawarframe_http_timeout=55)
    restored = load_runtime_config(registry, changed_environment)
    assert restored.aawarframe_http_timeout == 21
    assert restored.aawarframe_cache_dir == (tmp_path / "custom-data").resolve()
    assert password_file.read_text().strip() == "legacy-admin-password-123"


def test_runtime_config_validates_persisted_values():
    config = RuntimeConfig.model_validate({"aawarframe_http_timeout": 18})
    assert config.aawarframe_http_timeout == 18
    fresh = RuntimeConfig()
    assert fresh.aawarframe_admin_enabled is True
    assert fresh.aawarframe_admin_host == "127.0.0.1"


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
