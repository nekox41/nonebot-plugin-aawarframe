# Desc: 定义旧版环境变量配置及 WebUI 持久化运行配置。
# 旧版 Config 仅用于首次启动迁移；运行期配置以 registry.sqlite3 的 app_config 为准。

import json
import os
from pathlib import Path

from pydantic import AnyHttpUrl, BaseModel, Field


class Config(BaseModel):
    """Legacy NoneBot plugin config. Kept only to import existing deployments once."""

    aawarframe_cache_dir: Path = Path("data/aawarframe")
    aawarframe_worldstate_proxy: AnyHttpUrl | None = Field(default=None, repr=False)
    aawarframe_http_timeout: float = Field(default=30, gt=0, le=60)
    aawarframe_worldstate_ttl: float = Field(default=45, gt=0, le=180)
    aawarframe_market_ttl: float = Field(default=30, gt=0, le=90)
    aawarframe_render_concurrency: int = Field(default=2, ge=1, le=2)
    aawarframe_ocr_python: str | None = None
    aawarframe_riven_passive: bool = False
    aawarframe_riven_passive_threshold: float = Field(default=0.72, ge=0.0, le=1.0)
    aawarframe_riven_passive_cooldown: float = Field(default=60.0, ge=0.0, le=3600.0)
    aawarframe_admin_enabled: bool = True
    aawarframe_admin_host: str = "127.0.0.1"
    aawarframe_admin_port: int = Field(default=8443, ge=1024, le=65535)


class RuntimeConfig(BaseModel):
    """Authoritative runtime configuration, stored in the plugin SQLite settings table."""

    aawarframe_cache_dir: Path = Path("data/aawarframe")
    aawarframe_network_proxy: AnyHttpUrl | None = Field(default=None, repr=False)
    aawarframe_http_timeout: float = Field(default=30, gt=0, le=60)
    aawarframe_worldstate_ttl: float = Field(default=300, gt=0, le=300)
    aawarframe_market_ttl: float = Field(default=60, gt=0, le=60)
    aawarframe_network_policy_version: int = 1
    aawarframe_render_concurrency: int = Field(default=2, ge=1, le=2)
    aawarframe_ocr_python: str | None = None
    aawarframe_riven_passive: bool = False
    aawarframe_riven_passive_threshold: float = Field(default=0.72, ge=0.0, le=1.0)
    aawarframe_riven_passive_cooldown: float = Field(default=60.0, ge=0.0, le=3600.0)

    @classmethod
    def from_legacy(cls, legacy: Config) -> "RuntimeConfig":
        values = legacy.model_dump()
        values["aawarframe_network_proxy"] = values.pop("aawarframe_worldstate_proxy", None)
        values["aawarframe_worldstate_ttl"] = 300
        values["aawarframe_market_ttl"] = 60
        values["aawarframe_network_policy_version"] = 1
        values["aawarframe_cache_dir"] = Path(legacy.aawarframe_cache_dir).expanduser().resolve()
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
    """Load persisted config or perform an idempotent one-time legacy import."""
    raw, revision = registry.read_setting("app_config", None)
    first_import = raw is None
    if first_import:
        settings = RuntimeConfig.from_legacy(legacy)
        registry.write_setting("app_config", settings.persisted(), revision)

        pointer = Path("data/aawarframe/bootstrap.json")
        data_dir = (
            resolve_data_dir(settings.aawarframe_cache_dir)
            if pointer.is_file()
            else Path(settings.aawarframe_cache_dir).expanduser().resolve()
        )
        settings.aawarframe_cache_dir = resolve_data_dir(data_dir)
    else:
        raw = dict(raw)
        if "aawarframe_network_proxy" not in raw:
            raw["aawarframe_network_proxy"] = raw.pop("aawarframe_worldstate_proxy", None)
        else:
            raw.pop("aawarframe_worldstate_proxy", None)
        policy_version = int(raw.get("aawarframe_network_policy_version", 0))
        if policy_version < 1:
            raw.update({
                "aawarframe_http_timeout": 30,
                "aawarframe_worldstate_ttl": 300,
                "aawarframe_market_ttl": 60,
                "aawarframe_network_policy_version": 1,
            })
        settings = RuntimeConfig.model_validate(raw)
        settings.aawarframe_cache_dir = resolve_data_dir(settings.aawarframe_cache_dir)
        # 将旧代理字段和固定缓存策略写回数据库，完成一次性升级迁移。
        if policy_version < 1 or "aawarframe_worldstate_proxy" in raw:
            registry.write_setting("app_config", settings.persisted(), revision)

    return settings
