"""Typed application settings — single source of truth for all configuration.

Uses pydantic-settings to validate environment variables at startup.
A misconfigured deployment fails immediately with a clear message,
not three calls later with a cryptic 401.
"""

from enum import Enum
from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class AppEnv(str, Enum):
    """Runtime environment selector."""

    production = "production"
    dev_stub = "dev-stub"  # selects InMemoryAttendanceProvider — never in delivery
    test = "test"


class Settings(BaseSettings):
    """All configuration, validated once at startup."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: AppEnv = AppEnv.production

    # --- Azure AI Foundry (LLM) -----------------------------------------------
    azure_openai_endpoint: str
    azure_openai_deployment: str = "gpt-4.1-mini"
    azure_ai_scope: str = "https://ai.azure.com/.default"
    azure_openai_api_key: str | None = None  # fallback only

    # --- Voyon Folks API ------------------------------------------------------
    # Auth is per-session via frontend login; no credentials stored here.
    # The logged-in user's EmployeeId is used as manager ID for team-attendance.
    voyon_base_url: str | None = None
    voyon_timeout_seconds: float = 10.0
    voyon_max_retries: int = 3
    # Set False for local dev against a self-signed cert (e.g. IIS on localhost).
    # MUST stay True in production.
    voyon_verify_ssl: bool = True

    # --- Persistence ----------------------------------------------------------
    checkpoint_db_path: str = "./checkpoints.sqlite"

    # --- Observability --------------------------------------------------------
    log_level: str = "INFO"
    applicationinsights_connection_string: str | None = None

    # --- API Server -----------------------------------------------------------
    api_host: str = "0.0.0.0"
    api_port: int = 8000
    cors_origins: list[str] = Field(default_factory=lambda: ["*"])


@lru_cache
def get_settings() -> Settings:
    """Singleton settings instance. Raises on missing required vars at first call."""
    return Settings()  # type: ignore[call-arg]
