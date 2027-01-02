"""Centralized application configuration."""

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Load and validate application settings."""

    # Application settings
    app_name: str = "AgentReady"

    environment: Literal["development", "testing", "production"] = "development"

    debug: bool = False
    database_url: SecretStr | None = None
    api_token: SecretStr | None = None
    approved_origins: str = ""
    public_origins: str = "http://127.0.0.1:3000,http://localhost:3000"
    scans_per_minute: int = Field(default=6, ge=1, le=120)
    reads_per_minute: int = Field(default=120, ge=1, le=3000)

    # Maximum number of pages per website scan
    max_pages: int | None = Field(default=None, ge=1, le=100)

    @field_validator("max_pages", mode="before")
    @classmethod
    def parse_unlimited(cls, value: object) -> object:
        if isinstance(value, str) and value.strip().lower() in {
            "infinity",
            "unlimited",
        }:
            return None
        return value

    # Maximum waiting time for an HTTP response in seconds
    public_crawl_seconds: int = Field(default=30, ge=5, le=60)
    request_timeout: float = Field(default=10.0, gt=0, le=60)
    connect_timeout: float = Field(default=5.0, gt=0, le=60)
    max_response_bytes: int = Field(default=2_000_000, ge=1, le=20_000_000)
    max_redirects: int = Field(default=5, ge=0, le=10)

    # Maximum number of simultaneous requests
    max_concurrency: int = Field(default=5, ge=1, le=20)
    render_pages: int = Field(default=0, ge=0, le=10)
    sample_pages: int = Field(default=12, ge=1, le=50)
    check_llms: bool = False

    # Google Gemini API settings (server-side only; never exposed to clients)
    gemini_enabled: bool = False
    gemini_free_tier_verified: bool = False
    gemini_daily_request_limit: int = Field(default=10, ge=0, le=10000)
    gemini_monthly_request_limit: int = Field(default=100, ge=0, le=300000)
    gemini_monthly_token_limit: int = Field(default=500000, ge=0, le=100000000)
    gemini_max_concurrent_requests: int = Field(default=1, ge=1, le=4)
    gemini_per_scan_limit: int = Field(default=3, ge=1, le=10)
    gemini_api_key: SecretStr | None = None
    gemini_model: str = Field(default="gemini-2.5-flash", min_length=1, max_length=128)
    gemini_timeout_seconds: float = Field(default=30.0, gt=0, le=180)
    gemini_max_retries: int = Field(default=2, ge=0, le=5)
    gemini_requests_per_minute: int = Field(default=30, ge=1, le=600)
    gemini_max_tool_steps: int = Field(default=6, ge=1, le=15)
    gemini_max_output_tokens: int = Field(default=2048, ge=128, le=8192)
    gemini_max_run_tokens: int = Field(default=32000, ge=1000, le=200000)
    gemini_daily_token_limit: int = Field(default=250_000, ge=0, le=100_000_000)
    gemini_temperature: float = Field(default=0.1, ge=0.0, le=1.0)
    gemini_cache_ttl_seconds: int = Field(default=300, ge=0, le=86400)
    gemini_cache_max_entries: int = Field(default=256, ge=0, le=4096)

    # Public scanner hardening & optional shared stores / bot verification
    turnstile_secret_key: SecretStr | None = None
    public_ai_token_secret: SecretStr | None = None
    redis_url: SecretStr | None = None
    scan_storage_limit: int = Field(default=1000, ge=1, le=100000)
    scan_retention_purge_enabled: bool = False
    scan_retention_days: int = Field(default=90, ge=1, le=3650)

    @property
    def gemini_configured(self) -> bool:
        """Return True when Gemini is enabled and a non-blank API key is set."""
        key = (
            self.gemini_api_key.get_secret_value().strip()
            if self.gemini_api_key
            else ""
        )
        return self.gemini_enabled and bool(key)

    # Load configuration from the .env file
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )


# Cache settings to avoid repeatedly reading the .env file
@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
