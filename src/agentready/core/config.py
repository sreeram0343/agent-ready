"""Centralized application configuration."""

from functools import lru_cache
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Load and validate application settings."""

    # Application settings
    app_name: str = "AgentReady"

    environment: Literal["development", "testing", "production"] = (
        "development"
    )

    debug: bool = False

    # Maximum number of pages per website scan
    max_pages: int = Field(default=10, ge=1, le=100)

    # Maximum waiting time for an HTTP response in seconds
    request_timeout: float = Field(default=10.0, gt=0, le=60)

    # Maximum number of simultaneous requests
    max_concurrency: int = Field(default=5, ge=1, le=20)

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