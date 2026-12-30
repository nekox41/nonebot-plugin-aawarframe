"""Host-only deployment settings and code-owned runtime defaults.

Former WebUI/SQLite settings stay on disk for rollback, but no longer control
runtime behaviour. Only data location, OCR interpreter and Wiki credentials
remain deployment inputs; NoneBot/QQ configuration belongs to the host.
"""

import json
import os
from pathlib import Path
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, HttpUrl

RenderTheme = Literal["relay", "lacuna", "slice"]


def unique_prewarm_themes(themes: list[RenderTheme]) -> list[RenderTheme]:
    return list(dict.fromkeys(themes))


PrewarmThemes = Annotated[
    list[RenderTheme], Field(max_length=12), AfterValidator(unique_prewarm_themes)
]


class Config(BaseModel):
    """Deployment inputs only. Obsolete environment fields are ignored."""

    model_config = ConfigDict(extra="ignore")
    aawarframe_cache_dir: Path = Path("data/aawarframe")
    aawarframe_ocr_python: str | None = None
    # Wiki credentials/proxy remain host-only, never copied into runtime/database.
    aawarframe_wiki_username: str | None = None
    aawarframe_wiki_password: str | None = Field(default=None, repr=False)
    aawarframe_wiki_proxy: str | None = Field(default=None, repr=False)


class RuntimeConfig(BaseModel):
    """Code-owned defaults; not loaded from or written to SQLite app_config."""

    aawarframe_cache_dir: Path = Path("data/aawarframe")
    aawarframe_network_proxy: HttpUrl | None = Field(default=None, repr=False)
    aawarframe_http_timeout: float = Field(default=30, gt=0, le=60)
    aawarframe_worldstate_ttl: float = Field(default=300, gt=0, le=300)
    aawarframe_market_ttl: float = Field(default=60, gt=0, le=60)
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
    def from_legacy(cls, host: Config) -> "RuntimeConfig":
        """Retain deployment inputs, not any old WebUI/runtime customization."""
        return cls(
            aawarframe_cache_dir=host.aawarframe_cache_dir,
            aawarframe_ocr_python=host.aawarframe_ocr_python,
        )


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


def load_runtime_config(registry, host: Config) -> RuntimeConfig:
    """Use defaults without reading/mutating legacy settings or migration backups.

    The registry argument preserves the internal startup call contract; the
    existing database is intentionally not a configuration source anymore.
    """
    settings = RuntimeConfig.from_legacy(host)
    settings.aawarframe_cache_dir = resolve_data_dir(settings.aawarframe_cache_dir)
    return settings
