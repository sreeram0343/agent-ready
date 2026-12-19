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
    request_timeout: float = Field(default=10.0, gt=0, le=60)
    connect_timeout: float = Field(default=5.0, gt=0, le=60)
    max_response_bytes: int = Field(default=2_000_000, ge=1, le=20_000_000)
    max_redirects: int = Field(default=5, ge=0, le=10)

    # Maximum number of simultaneous requests
    max_concurrency: int = Field(default=5, ge=1, le=20)
    render_pages: int = Field(default=0, ge=0, le=10)
    sample_pages: int = Field(default=12, ge=1, le=50)
    check_llms: bool = False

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
