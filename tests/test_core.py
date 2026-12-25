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
    import io
    import json

    buf = io.StringIO()
    root = logging.getLogger()
    prev_level = root.level
    prev_handlers = list(root.handlers)
    try:
        with patch("agentready.core.logger.get_settings") as settings:
            settings.return_value.debug = debug
            configure_logging(stream=buf)
            assert root.level == level
            logging.getLogger("agentready.test").info('{"event":"ping","status":200}')
        record = json.loads(buf.getvalue().splitlines()[-1])
        assert record["event"] == "ping"
        assert record["status"] == 200
        assert record["level"] == "INFO"
    finally:
        root.setLevel(prev_level)
        root.handlers = prev_handlers
    assert get_logger("analyzer").name == "analyzer"


def test_require_single_worker(monkeypatch: pytest.MonkeyPatch) -> None:
    from agentready.core.limits import require_single_worker

    monkeypatch.setenv("WEB_CONCURRENCY", "2")
    with pytest.raises(RuntimeError, match="REDIS_URL"):
        require_single_worker(shared_store_configured=False)
    # Allowed when shared Redis store is configured
    require_single_worker(shared_store_configured=True)
    monkeypatch.setenv("WEB_CONCURRENCY", "1")
    require_single_worker(shared_store_configured=False)


def test_fetch_error() -> None:
    error = WebsiteTimeoutError("Timed out", 504)
    assert isinstance(error, WebsiteFetchError)
    assert isinstance(error, AgentReadyError)
    assert error.status_code == 504
    assert str(error) == "Timed out"
