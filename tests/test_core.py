"""Regression tests for the original application infrastructure."""

import logging
from unittest.mock import patch

import pytest
from pydantic import ValidationError

from agentready.core.config import Settings, get_settings
from agentready.core.exceptions import (
    AgentReadyError,
    WebsiteFetchError,
    WebsiteTimeoutError,
)
from agentready.core.logger import configure_logging, get_logger


@pytest.mark.parametrize(
    "field,value",
    [
        ("environment", "unknown"),
        ("max_pages", 0),
        ("max_pages", 101),
        ("request_timeout", 0),
        ("request_timeout", 61),
        ("max_concurrency", 0),
        ("max_concurrency", 21),
    ],
)
def test_invalid_settings(field: str, value: object) -> None:
    with pytest.raises(ValidationError) as error:
        Settings(_env_file=None, **{field: value})
    assert (field,) in [item["loc"] for item in error.value.errors()]


def test_settings_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    get_settings.cache_clear()
    try:
        monkeypatch.setenv("MAX_PAGES", "12")
        settings = get_settings()
        assert settings.max_pages == 12
        monkeypatch.setenv("MAX_PAGES", "13")
        assert get_settings() is settings
    finally:
        get_settings.cache_clear()


def test_unlimited_pages() -> None:
    assert Settings(_env_file=None, max_pages="infinity").max_pages is None


@pytest.mark.parametrize("debug,level", [(True, logging.DEBUG), (False, logging.INFO)])
def test_logging(debug: bool, level: int) -> None:
    # Avoid replacing pytest's own logging handlers.
    with (
        patch("agentready.core.logger.get_settings") as settings,
        patch("logging.basicConfig") as configure,
    ):
        settings.return_value.debug = debug
        configure_logging()
        assert configure.call_args.kwargs["level"] == level
    assert get_logger("analyzer").name == "analyzer"


def test_fetch_error() -> None:
    error = WebsiteTimeoutError("Timed out", 504)
    assert isinstance(error, WebsiteFetchError)
    assert isinstance(error, AgentReadyError)
    assert error.status_code == 504
    assert str(error) == "Timed out"
