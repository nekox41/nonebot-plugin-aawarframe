import json
from pathlib import Path

import pytest

from nonebot_plugin_aawarframe.config import Config, RuntimeConfig, load_runtime_config


class SettingsRegistry:
    def __init__(self):
        self.values = {}

    def read_setting(self, key, default):
        value = self.values.get(key)
        return (value[0], value[1]) if value else (default, 0)

    def write_settings(self, values, revisions):
        if set(values) != set(revisions):
            raise ValueError("配置值与 revision 集合不匹配")
        for key, revision in revisions.items():
            current = self.values.get(key, (None, 0))[1]
            if current != revision:
                raise ValueError("配置已修改，请刷新后重试")
        next_revisions = {}
        for key, value in values.items():
            next_revision = revisions[key] + 1
            self.values[key] = (value, next_revision)
            next_revisions[key] = next_revision
        return next_revisions

    def write_setting(self, key, value, revision):
        return self.write_settings({key: value}, {key: revision})[key]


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
    assert (
        Path(stored_path) if Path(stored_path).is_absolute() else Path.cwd() / stored_path
    ).resolve() == (tmp_path / "custom-data").resolve()

    assert not (tmp_path / "custom-data" / "admin" / "password").exists()
    report = registry.values["config_migration_report"][0]
    assert report["status"] == "initialized"
    assert report["source"] == "nonebot_plugin_config"
    assert "aawarframe_http_timeout" in report["preserved_fields"]
    assert "aawarframe_riven_passive" in report["preserved_fields"]
    assert "aawarframe_render_concurrency" in report["defaulted_fields"]
    assert report["backup_key"] is None

    # Later environment values must not overwrite the persisted WebUI configuration.
    changed_environment = Config(aawarframe_http_timeout=55)
    restored = load_runtime_config(registry, changed_environment)
    assert restored.aawarframe_http_timeout == 21
    assert restored.aawarframe_cache_dir == (tmp_path / "custom-data").resolve()


def test_runtime_config_validates_persisted_values():
    config = RuntimeConfig.model_validate({"aawarframe_http_timeout": 18})
    assert config.aawarframe_http_timeout == 18
    assert RuntimeConfig().aawarframe_http_timeout == 30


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


def test_old_persisted_config_migrates_with_backup_and_field_report(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    registry = SettingsRegistry()
    original = {
        "aawarframe_cache_dir": str(tmp_path / "data"),
        "aawarframe_worldstate_proxy": "http://alice:secret@old-proxy.example:8080",
        "aawarframe_http_timeout": 12,
        "aawarframe_worldstate_ttl": 45,
        "aawarframe_market_ttl": 30,
        "aawarframe_admin_enabled": False,
        "aawarframe_admin_host": "0.0.0.0",
        "aawarframe_admin_port": 9999,
        "legacy_unknown_setting": "private-value",
    }
    registry.values["app_config"] = (original, 1)

    migrated = load_runtime_config(registry, Config())

    assert migrated.aawarframe_http_timeout == 12
    assert migrated.aawarframe_network_proxy is None
    assert migrated.aawarframe_worldstate_ttl == 300
    assert migrated.aawarframe_market_ttl == 60
    assert migrated.aawarframe_network_policy_version == 1
    assert migrated.aawarframe_config_schema_version == 2
    assert registry.values["app_config"][1] == 2
    assert registry.values["app_config"][0]["aawarframe_config_schema_version"] == 2

    backup_key = "app_config_legacy_s0_n0"
    assert registry.values[backup_key][0] == original
    report = registry.values["config_migration_report"][0]
    assert report["status"] == "migrated"
    assert report["source"] == "sqlite_app_config"
    assert report["backup_key"] == backup_key
    assert "aawarframe_http_timeout" in report["preserved_fields"]
    assert "aawarframe_network_proxy" in report["defaulted_fields"]
    assert set(report["normalized_fields"]) == {
        "aawarframe_worldstate_ttl",
        "aawarframe_market_ttl",
    }
    assert {
        "aawarframe_worldstate_proxy",
        "aawarframe_admin_enabled",
        "aawarframe_admin_host",
        "aawarframe_admin_port",
        "legacy_unknown_setting",
    }.issubset(report["ignored_fields"])
    assert any("未自动启用" in warning for warning in report["warnings"])
    # The WebUI report must not disclose the old proxy credentials or arbitrary values.
    serialized_report = json.dumps(report)
    for secret in ("alice", "secret", "private-value"):
        assert secret not in serialized_report

    # Migration is idempotent and does not bump the revision on every restart.
    revision = registry.values["app_config"][1]
    restored = load_runtime_config(registry, Config(aawarframe_http_timeout=55))
    assert restored.aawarframe_http_timeout == 12
    assert registry.values["app_config"][1] == revision


def test_future_config_schema_is_rejected_without_mutating_existing_data(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    registry = SettingsRegistry()
    original = {
        "aawarframe_config_schema_version": 99,
        "aawarframe_network_policy_version": 1,
        "aawarframe_http_timeout": 12,
    }
    registry.values["app_config"] = (original, 4)

    with pytest.raises(RuntimeError, match="不支持更高版本"):
        load_runtime_config(registry, Config())

    assert registry.values["app_config"] == (original, 4)


@pytest.mark.parametrize(
    "version",
    [True, -1, 1.5, "1.5"],
)
def test_malformed_config_schema_version_is_rejected_without_mutation(
    version, tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    registry = SettingsRegistry()
    original = {
        "aawarframe_config_schema_version": version,
        "aawarframe_network_policy_version": 1,
        "aawarframe_http_timeout": 12,
    }
    registry.values["app_config"] = (original, 3)

    with pytest.raises(RuntimeError, match="版本字段损坏"):
        load_runtime_config(registry, Config())

    assert registry.values["app_config"] == (original, 3)


def test_first_import_reports_ignored_legacy_environment_fields(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    registry = SettingsRegistry()
    legacy = Config(
        aawarframe_worldstate_proxy="http://alice:secret@old-proxy.example:8080",
        aawarframe_worldstate_ttl=45,
        aawarframe_market_ttl=30,
    )

    settings = load_runtime_config(registry, legacy)

    assert settings.aawarframe_network_proxy is None
    report = registry.values["config_migration_report"][0]
    assert "aawarframe_worldstate_proxy" in report["ignored_fields"]
    assert "aawarframe_worldstate_ttl" in report["ignored_fields"]
    assert "aawarframe_market_ttl" in report["ignored_fields"]
    assert any("未自动启用" in warning for warning in report["warnings"])
    assert any("固定为当前策略" in warning for warning in report["warnings"])
    serialized_report = json.dumps(report)
    assert "alice" not in serialized_report
    assert "secret" not in serialized_report


def test_runtime_config_from_legacy_discards_deprecated_cache_and_proxy_fields():
    legacy = Config(
        aawarframe_http_timeout=17,
        aawarframe_worldstate_proxy="http://old-proxy.example:8080",
        aawarframe_worldstate_ttl=45,
        aawarframe_market_ttl=30,
    )

    current = RuntimeConfig.from_legacy(legacy)

    assert current.aawarframe_http_timeout == 17
    assert current.aawarframe_network_proxy is None
    assert current.aawarframe_worldstate_ttl == 300
    assert current.aawarframe_market_ttl == 60


def test_schema_one_defaults_theme_without_overwriting_existing_fields(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    registry = SettingsRegistry()
    original = RuntimeConfig(aawarframe_http_timeout=19).persisted()
    original["aawarframe_config_schema_version"] = 1
    del original["aawarframe_render_theme"]
    del original["aawarframe_qq_native_keyboard"]
    registry.values["app_config"] = (original, 3)
    restored = load_runtime_config(registry, Config(aawarframe_render_theme="slice"))
    assert restored.aawarframe_render_theme == "lacuna"
    assert restored.aawarframe_qq_native_keyboard is False
    assert restored.aawarframe_http_timeout == 19
    assert registry.values["app_config_legacy_s1_n1"][0] == original
    stored_revision = registry.values["app_config"][1]
    load_runtime_config(registry, Config())
    assert registry.values["app_config"][1] == stored_revision


def test_wiki_credentials_never_migrate_into_persisted_sqlite_config(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    registry = SettingsRegistry()
    legacy = Config(
        aawarframe_wiki_username="huiji_user",
        aawarframe_wiki_password="super-secret-password",
        aawarframe_wiki_proxy="socks5h://wiki-only-proxy.internal:40000",
    )

    settings = load_runtime_config(registry, legacy)

    assert settings.aawarframe_cache_dir.is_dir()
    stored = json.dumps(registry.values, ensure_ascii=False)
    assert "huiji_user" not in stored
    assert "super-secret-password" not in stored
    assert "wiki-only-proxy.internal" not in stored
    report = registry.values["config_migration_report"][0]
    assert "aawarframe_wiki_username" not in report["ignored_fields"]
    assert "aawarframe_wiki_password" not in report["ignored_fields"]
    assert "aawarframe_wiki_proxy" not in report["ignored_fields"]
