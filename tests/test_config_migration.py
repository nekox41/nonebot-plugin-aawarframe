"""Default runtime configuration must preserve old data without reusing WebUI settings."""

import json
from pathlib import Path

import pytest

from nonebot_plugin_aawarframe.config import (
    Config,
    RuntimeConfig,
    load_runtime_config,
    resolve_data_dir,
)


class Registry:
    def __init__(self):
        self.values = {
            "app_config": (
                {
                    "aawarframe_http_timeout": 7,
                    "aawarframe_render_theme": "slice",
                    "aawarframe_network_proxy": "http://old:secret@proxy.invalid",
                    "aawarframe_cache_dir": "/do-not-recover-stale-path",
                    "aawarframe_config_schema_version": 99,
                },
                17,
            ),
            "control": ({"acl": {"deny_users": ["someone"]}}, 9),
            "qq_groups": ({"bot/qq-group:group": False}, 2),
            "config_migration_report": ({"summary": "old report"}, 1),
        }

    def read_setting(self, *_):
        raise AssertionError("Removed WebUI settings must not be read")

    def write_setting(self, *_):
        raise AssertionError("Legacy settings must not be overwritten")

    def write_settings(self, *_):
        raise AssertionError("Legacy settings must not be overwritten")


def test_legacy_database_and_env_settings_are_ignored_without_mutation(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    registry = Registry()
    previous = json.dumps(registry.values, sort_keys=True)
    host = Config(
        aawarframe_cache_dir=tmp_path / "custom-data",
        aawarframe_http_timeout=55,
        aawarframe_render_theme="slice",
        aawarframe_network_proxy="file://old",
        aawarframe_render_concurrency=1,
        aawarframe_weekly_prewarm_enabled=False,
        aawarframe_weekly_prewarm_themes=["relay"],
        aawarframe_riven_passive=True,
        aawarframe_qq_native_keyboard=True,
        aawarframe_admin_enabled=True,
    )
    for _ in range(2):
        settings = load_runtime_config(registry, host)
        assert settings.aawarframe_http_timeout == 30
        assert settings.aawarframe_render_theme == "lacuna"
        assert settings.aawarframe_network_proxy is None
        assert settings.aawarframe_render_concurrency == 2
        assert settings.aawarframe_weekly_prewarm_enabled is True
        assert settings.aawarframe_weekly_prewarm_themes == []
        assert settings.aawarframe_riven_passive is False
        assert settings.aawarframe_riven_passive_threshold == 0.72
        assert settings.aawarframe_riven_passive_cooldown == 60
        assert settings.aawarframe_qq_native_keyboard is False
        assert settings.aawarframe_worldstate_ttl == 300
        assert settings.aawarframe_market_ttl == 60
        assert settings.aawarframe_cache_dir == (tmp_path / "custom-data").resolve()
    assert json.dumps(registry.values, sort_keys=True) == previous


def test_host_only_credentials_and_interpreter_do_not_enter_runtime(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    registry = Registry()
    host = Config(
        aawarframe_cache_dir=tmp_path / "data",
        aawarframe_ocr_python="python-for-ocr",
        aawarframe_wiki_username="wiki-user",
        aawarframe_wiki_password="secret-pw",
        aawarframe_wiki_proxy="socks5h://private-wiki-proxy:40000",
    )
    settings = load_runtime_config(registry, host)
    assert settings.aawarframe_ocr_python == "python-for-ocr"
    assert not any("wiki" in field for field in RuntimeConfig.model_fields)
    assert "secret-pw" not in repr(host)
    assert "private-wiki-proxy" not in repr(host)
    assert "wiki-user" not in settings.model_dump_json()
    assert "secret-pw" not in json.dumps(registry.values)


def test_fresh_install_uses_defaults_and_does_not_create_management_data(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    settings = load_runtime_config(Registry(), Config())
    assert settings.aawarframe_cache_dir == (tmp_path / "data/aawarframe").resolve()
    assert settings.aawarframe_cache_dir.is_dir()
    assert Path("data/aawarframe/bootstrap.json").is_file()
    assert not (settings.aawarframe_cache_dir / "admin").exists()


def test_relative_data_directory_pointer_survives_deployment_move(tmp_path, monkeypatch):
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


@pytest.mark.parametrize("value", ["not json", "{}", '{"data_dir": []}', '{"data_dir":"missing"}'])
def test_invalid_pointer_fails_without_creating_empty_database(tmp_path, monkeypatch, value):
    monkeypatch.chdir(tmp_path)
    pointer = Path("data/aawarframe/bootstrap.json")
    pointer.parent.mkdir(parents=True)
    pointer.write_text(value)
    with pytest.raises(RuntimeError):
        load_runtime_config(Registry(), Config())
    assert not Path("data/aawarframe/registry.sqlite3").exists()
    assert pointer.read_text() == value


async def test_real_runtime_preserves_legacy_settings_and_subscriptions(tmp_path, monkeypatch):
    from nonebot_plugin_aawarframe.bootstrap import Runtime
    from nonebot_plugin_aawarframe.grq import GameResourceQuery
    from nonebot_plugin_aawarframe.initialization.pipeline import ensure_offline

    monkeypatch.chdir(tmp_path)
    data = tmp_path / "existing-data"
    ensure_offline(data)
    grq = GameResourceQuery(data / "registry.sqlite3")
    old = {
        "app_config": {"aawarframe_render_theme": "slice", "aawarframe_http_timeout": 2},
        "control": {"acl": {"deny_users": ["blocked"]}},
        "qq_groups": {"bot/qq-group:group": False},
        "config_migration_report": {"summary": "keep"},
    }
    for key, value in old.items():
        grq.write_setting(key, value, 0)
    # The settings can stay available for rollback; defaults must not rewrite them.
    runtime = Runtime(Config(aawarframe_cache_dir=data), grq)
    try:
        assert runtime.renderer.theme == "lacuna"
        assert runtime.http.client.timeout.read == 30
        assert runtime.control.permits_feature("help", "blocked", "qq-group:group")
        assert runtime.control.group_enabled("bot", "qq-group:group")
        for key, value in old.items():
            assert grq.read_setting(key, None) == (value, 1)
        assert runtime.ocr.process is None
        # Closing/reopening keeps the real subscription database in place.
        assert (data / "subscriptions.sqlite3").is_file()
    finally:
        await runtime.close()
    assert (data / "subscriptions.sqlite3").is_file()


def test_existing_pointer_keeps_host_interpreter_and_wiki_injection(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from nonebot_plugin_aawarframe import bootstrap

    monkeypatch.chdir(tmp_path)
    data = tmp_path / "old-data"
    data.mkdir()
    pointer = Path("data/aawarframe/bootstrap.json")
    pointer.parent.mkdir(parents=True)
    pointer.write_text(json.dumps({"data_dir": str(data)}))
    original = pointer.read_bytes()
    host = Config(
        aawarframe_cache_dir=tmp_path / "unused",
        aawarframe_ocr_python="/opt/ocr/python",
        aawarframe_wiki_username="wiki-user",
        aawarframe_wiki_password="secret-pw",
        aawarframe_wiki_proxy="socks5h://127.0.0.1:40000",
    )
    captured = {}
    registry = object()

    def runtime(config, grq, **kwargs):
        captured.update(config=config, grq=grq, **kwargs)
        return SimpleNamespace(config=config)

    monkeypatch.setattr(bootstrap, "_runtime", None)
    monkeypatch.setattr(bootstrap, "get_plugin_config", lambda _: host)
    monkeypatch.setattr(bootstrap, "ensure_offline", lambda _: None)
    monkeypatch.setattr(bootstrap, "GameResourceQuery", lambda _: registry)
    monkeypatch.setattr(bootstrap, "Runtime", runtime)
    result = bootstrap.get_runtime()
    assert result.config.aawarframe_cache_dir == data
    assert result.config.aawarframe_ocr_python == "/opt/ocr/python"
    assert result.config.aawarframe_render_theme == "lacuna"
    assert captured["grq"] is registry
    assert captured["wiki_username"] == "wiki-user"
    assert captured["wiki_password"] == "secret-pw"
    assert captured["wiki_proxy"] == "socks5h://127.0.0.1:40000"
    assert pointer.read_bytes() == original
    assert not (tmp_path / "unused").exists()
