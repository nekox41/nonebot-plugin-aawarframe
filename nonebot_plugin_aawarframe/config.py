# Desc: 定义插件配置及 WebUI 持久化运行配置。

import json
import os
from pathlib import Path
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, Field, HttpUrl

RenderTheme = Literal["relay", "lacuna", "slice"]


def unique_prewarm_themes(themes: list[RenderTheme]) -> list[RenderTheme]:
    return list(dict.fromkeys(themes))


PrewarmThemes = Annotated[
    list[RenderTheme], Field(max_length=12), AfterValidator(unique_prewarm_themes)
]


class Config(BaseModel):
    """NoneBot plugin configuration for fresh installations."""

    aawarframe_cache_dir: Path = Path("data/aawarframe")
    aawarframe_network_proxy: HttpUrl | None = Field(default=None, repr=False)
    # Transitional aliases: accepted only to report old environment settings, never applied.
    aawarframe_worldstate_proxy: str | None = Field(default=None, repr=False)
    aawarframe_worldstate_ttl: float | None = None
    aawarframe_market_ttl: float | None = None
    aawarframe_http_timeout: float = Field(default=30, gt=0, le=60)
    aawarframe_render_concurrency: int = Field(default=2, ge=1, le=2)
    aawarframe_render_theme: RenderTheme = "lacuna"
    aawarframe_weekly_prewarm_enabled: bool = True
    aawarframe_weekly_prewarm_themes: PrewarmThemes = Field(default_factory=list)
    aawarframe_qq_native_keyboard: bool = False
    aawarframe_ocr_python: str | None = None
    aawarframe_riven_passive: bool = False
    aawarframe_riven_passive_threshold: float = Field(default=0.72, ge=0.0, le=1.0)
    aawarframe_riven_passive_cooldown: float = Field(default=60.0, ge=0.0, le=3600.0)
    aawarframe_admin_enabled: bool = True
    aawarframe_admin_host: str = "127.0.0.1"
    aawarframe_admin_port: int = Field(default=8443, ge=1024, le=65535)
    # 灰机 Wiki 凭据与独立代理只从 NoneBot 配置文件读取，不迁入 SQLite，也不通过 WebUI 返回。
    aawarframe_wiki_username: str | None = None
    aawarframe_wiki_password: str | None = Field(default=None, repr=False)
    aawarframe_wiki_proxy: str | None = Field(default=None, repr=False)


class RuntimeConfig(BaseModel):
    """Authoritative runtime configuration, stored in the plugin SQLite settings table."""

    aawarframe_cache_dir: Path = Path("data/aawarframe")
    aawarframe_network_proxy: HttpUrl | None = Field(default=None, repr=False)
    aawarframe_http_timeout: float = Field(default=30, gt=0, le=60)
    aawarframe_worldstate_ttl: float = Field(default=300, gt=0, le=300)
    aawarframe_market_ttl: float = Field(default=60, gt=0, le=60)
    aawarframe_network_policy_version: int = 1
    aawarframe_config_schema_version: int = 2
    aawarframe_render_concurrency: int = Field(default=2, ge=1, le=2)
    aawarframe_render_theme: RenderTheme = "lacuna"
    aawarframe_weekly_prewarm_enabled: bool = True
    aawarframe_weekly_prewarm_themes: PrewarmThemes = Field(default_factory=list)
    aawarframe_qq_native_keyboard: bool = False
    aawarframe_ocr_python: str | None = None
    aawarframe_riven_passive: bool = False
    aawarframe_riven_passive_threshold: float = Field(default=0.72, ge=0.0, le=1.0)
    aawarframe_riven_passive_cooldown: float = Field(default=60.0, ge=0.0, le=3600.0)

    @classmethod
    def from_legacy(cls, legacy: Config) -> "RuntimeConfig":
        values = legacy.model_dump()
        for field in (
            "aawarframe_worldstate_proxy",
            "aawarframe_worldstate_ttl",
            "aawarframe_market_ttl",
            "aawarframe_admin_enabled",
            "aawarframe_admin_host",
            "aawarframe_admin_port",
            "aawarframe_wiki_username",
            "aawarframe_wiki_password",
            "aawarframe_wiki_proxy",
        ):
            values.pop(field, None)
        return cls.model_validate(values)

    def persisted(self) -> dict:
        return self.model_dump(mode="json")


def resolve_data_dir(legacy_dir: Path) -> Path:
    """Resolve data directory from a one-time pointer, preserving custom legacy paths."""
    pointer = Path("data/aawarframe/bootstrap.json")
    if pointer.is_file():
        try:
            value = json.loads(pointer.read_text(encoding="utf-8"))
            configured = value.get("data_dir")
            if not isinstance(configured, str) or not configured:
                raise ValueError("缺少 data_dir")
            configured_path = Path(configured).expanduser()
            selected = (
                (Path.cwd() / configured_path).resolve()
                if not configured_path.is_absolute()
                else configured_path.resolve()
            )
        except (OSError, ValueError, AttributeError) as exc:
            raise RuntimeError("数据目录定位文件损坏，已停止启动以避免创建空白数据目录。") from exc
        if not selected.is_dir():
            raise RuntimeError(f"已配置的数据目录不存在：{selected}")
        return selected

    selected = Path(legacy_dir).expanduser().resolve()
    selected.mkdir(parents=True, exist_ok=True)
    pointer.parent.mkdir(parents=True, exist_ok=True)
    temporary = pointer.with_suffix(".tmp")
    try:
        stored_path = selected.relative_to(Path.cwd().resolve()).as_posix()
    except ValueError:
        stored_path = str(selected)
    temporary.write_text(
        json.dumps({"data_dir": stored_path}, ensure_ascii=False), encoding="utf-8"
    )
    os.chmod(temporary, 0o600)
    temporary.replace(pointer)
    return selected


def load_runtime_config(registry, legacy: Config) -> RuntimeConfig:
    """Load, validate, and safely migrate persisted runtime configuration."""
    raw, revision = registry.read_setting("app_config", None)
    if raw is None:
        settings = RuntimeConfig.from_legacy(legacy)
        settings.aawarframe_cache_dir = Path(settings.aawarframe_cache_dir).expanduser().resolve()
        settings.aawarframe_cache_dir = resolve_data_dir(settings.aawarframe_cache_dir)

        internal_fields = {
            "aawarframe_config_schema_version",
            "aawarframe_network_policy_version",
            "aawarframe_worldstate_ttl",
            "aawarframe_market_ttl",
        }
        reportable_fields = set(RuntimeConfig.model_fields) - internal_fields
        host_only_fields = {
            "aawarframe_wiki_username",
            "aawarframe_wiki_password",
            "aawarframe_wiki_proxy",
        }
        provided_fields = set(getattr(legacy, "model_fields_set", set()))
        imported_fields = sorted(provided_fields & reportable_fields)
        defaulted_fields = sorted(reportable_fields - provided_fields)
        ignored_fields = sorted(provided_fields - reportable_fields - host_only_fields)
        warnings = []
        if getattr(legacy, "aawarframe_worldstate_proxy", None):
            warnings.append(
                "检测到旧版世界状态代理配置。为避免将其意外扩大为全局代理，该值未自动启用；"
                "请在网络设置中重新配置。"
            )
        if (
            getattr(legacy, "aawarframe_worldstate_ttl", None) is not None
            or getattr(legacy, "aawarframe_market_ttl", None) is not None
        ):
            warnings.append("旧版缓存 TTL 已固定为当前策略，原有自定义值不会继续生效。")
        if ignored_fields:
            warnings.append("以下旧配置字段已不再生效：" + "、".join(ignored_fields) + "。")
        _, report_revision = registry.read_setting("config_migration_report", None)
        registry.write_settings(
            {
                "app_config": settings.persisted(),
                "config_migration_report": {
                    "status": "initialized",
                    "source": "nonebot_plugin_config",
                    "from_schema_version": None,
                    "from_network_policy_version": None,
                    "to_schema_version": settings.aawarframe_config_schema_version,
                    "to_network_policy_version": settings.aawarframe_network_policy_version,
                    "backup_key": None,
                    "preserved_fields": imported_fields,
                    "defaulted_fields": defaulted_fields,
                    "normalized_fields": [],
                    "ignored_fields": ignored_fields,
                    "warnings": warnings,
                    "summary": (
                        "首次启动已从 NoneBot 插件配置导入可识别的设置；"
                        "此后以 SQLite 中的配置为唯一来源。"
                    ),
                },
            },
            {
                "app_config": revision,
                "config_migration_report": report_revision,
            },
        )
        return settings

    raw = dict(raw)
    schema_version = raw.get("aawarframe_config_schema_version", 0)
    network_policy_version = raw.get("aawarframe_network_policy_version", 0)
    if (
        type(schema_version) is not int
        or schema_version < 0
        or type(network_policy_version) is not int
        or network_policy_version < 0
    ):
        raise RuntimeError("AaWarframe 配置版本字段损坏，已停止启动以保护现有配置。")

    current_schema = 2
    current_network_policy = 1
    if schema_version > current_schema or network_policy_version > current_network_policy:
        raise RuntimeError(
            "当前插件版本不支持更高版本的配置格式。请升级插件，不要删除或覆盖现有配置。"
        )

    if schema_version < current_schema or network_policy_version < current_network_policy:
        original = dict(raw)
        warnings = []
        deprecated = sorted(
            key
            for key in (
                "aawarframe_worldstate_proxy",
                "aawarframe_admin_enabled",
                "aawarframe_admin_host",
                "aawarframe_admin_port",
                "aawarframe_wiki_username",
                "aawarframe_wiki_password",
                "aawarframe_wiki_proxy",
            )
            if key in raw
        )
        if raw.get("aawarframe_worldstate_proxy"):
            warnings.append(
                "检测到旧版世界状态代理配置。为避免将原本仅用于世界状态的代理意外扩大为全局代理，"
                "该值未自动启用；请在网络设置中重新配置。旧配置快照已备份。"
            )
        if any(key.startswith("aawarframe_admin_") for key in deprecated):
            warnings.append("旧版独立管理服务配置已废弃，WebUI 现在复用 NoneBot FastAPI Driver。")

        # These cache intervals are now fixed runtime policy, not user settings.
        normalized_fields = []
        for field, fixed_value in (
            ("aawarframe_worldstate_ttl", 300),
            ("aawarframe_market_ttl", 60),
        ):
            if raw.get(field, fixed_value) != fixed_value:
                normalized_fields.append(field)
            raw[field] = fixed_value

        raw["aawarframe_config_schema_version"] = current_schema
        raw["aawarframe_network_policy_version"] = current_network_policy
        settings = RuntimeConfig.model_validate(raw)
        settings.aawarframe_cache_dir = resolve_data_dir(settings.aawarframe_cache_dir)

        current_fields = set(RuntimeConfig.model_fields)
        internal_fields = {
            "aawarframe_config_schema_version",
            "aawarframe_network_policy_version",
            "aawarframe_worldstate_ttl",
            "aawarframe_market_ttl",
        }
        preserved_fields = sorted(
            key
            for key in original
            if key in current_fields and key not in internal_fields and key not in normalized_fields
        )
        defaulted_fields = sorted(key for key in current_fields - set(original) - internal_fields)
        ignored_fields = sorted(key for key in original if key not in current_fields)
        backup_key = f"app_config_legacy_s{schema_version}_n{network_policy_version}"
        backup, backup_revision = registry.read_setting(backup_key, None)
        _, report_revision = registry.read_setting("config_migration_report", None)
        updates = {
            "app_config": settings.persisted(),
            "config_migration_report": {
                "status": "migrated",
                "source": "sqlite_app_config",
                "from_schema_version": schema_version,
                "from_network_policy_version": network_policy_version,
                "to_schema_version": current_schema,
                "to_network_policy_version": current_network_policy,
                "backup_key": backup_key,
                "preserved_fields": preserved_fields,
                "defaulted_fields": defaulted_fields,
                "normalized_fields": sorted(normalized_fields),
                "ignored_fields": ignored_fields,
                "warnings": warnings,
                "summary": "配置格式已自动升级；迁移前的完整快照已保留，可用于排查和恢复。",
            },
        }
        revisions = {
            "app_config": revision,
            "config_migration_report": report_revision,
        }
        if backup is None:
            updates[backup_key] = original
            revisions[backup_key] = backup_revision
        registry.write_settings(updates, revisions)
        return settings

    settings = RuntimeConfig.model_validate(raw)
    settings.aawarframe_cache_dir = resolve_data_dir(settings.aawarframe_cache_dir)
    return settings
