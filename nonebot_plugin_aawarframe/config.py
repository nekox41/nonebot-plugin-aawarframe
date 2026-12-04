"""Runtime configuration persisted locally; fresh installs never read plugin env vars."""
from pathlib import Path
from pydantic import AnyHttpUrl, BaseModel, Field


class RuntimeConfig(BaseModel):
    """Authoritative runtime configuration stored in registry.sqlite3."""
    aawarframe_cache_dir: Path = Path("data/aawarframe")
    aawarframe_worldstate_proxy: AnyHttpUrl | None = Field(default=None, repr=False)
    aawarframe_http_timeout: float = Field(default=12, gt=0, le=60)
    aawarframe_worldstate_ttl: float = Field(default=45, gt=0, le=180)
    aawarframe_market_ttl: float = Field(default=30, gt=0, le=90)
    aawarframe_render_concurrency: int = Field(default=2, ge=1, le=2)
    aawarframe_ocr_python: str | None = None
    aawarframe_riven_passive: bool = False
    aawarframe_riven_passive_threshold: float = Field(default=0.72, ge=0.0, le=1.0)
    aawarframe_riven_passive_cooldown: float = Field(default=60.0, ge=0.0, le=3600.0)
    aawarframe_admin_port: int = Field(default=8443, ge=1024, le=65535)

    def persisted(self) -> dict:
        return self.model_dump(mode="json")


def load_runtime_config(registry) -> RuntimeConfig:
    """Load persisted settings or initialize clean defaults; never import environment config."""
    raw, revision = registry.read_setting("app_config", None)
    if raw is None:
        settings = RuntimeConfig()
        registry.write_setting("app_config", settings.persisted(), revision)
        return settings
    return RuntimeConfig.model_validate(raw)
