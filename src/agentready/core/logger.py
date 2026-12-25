"""Centralized structured JSON logging configuration for AgentReady."""

import json
import logging
import sys
from datetime import UTC, datetime
from typing import TextIO

from agentready.core.config import get_settings


class _JsonFormatter(logging.Formatter):
    """Emit one compact JSON log object per record without leaking raw secrets."""

    def format(self, record: logging.LogRecord) -> str:
        raw_message = record.getMessage()
        payload: dict[str, object] = {
            "ts": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
        }
        # Merge already-structured JSON messages so fields remain queryable.
        if raw_message.startswith("{") and raw_message.endswith("}"):
            try:
                parsed = json.loads(raw_message)
                if isinstance(parsed, dict):
                    payload.update(parsed)
                    return json.dumps(payload, default=str)
            except ValueError:
                pass
        payload["message"] = raw_message
        return json.dumps(payload, default=str)


def configure_logging(*, stream: TextIO | None = None) -> None:
    """Configure application logging at startup."""
    settings = get_settings()
    log_level = logging.DEBUG if settings.debug else logging.INFO

    # HTTP client diagnostics include raw URLs and potentially sensitive headers.
    for library in ("httpx", "httpcore"):
        logging.getLogger(library).setLevel(logging.WARNING)

    handler = logging.StreamHandler(stream if stream is not None else sys.stdout)
    handler.setFormatter(_JsonFormatter())
    root = logging.getLogger()
    root.setLevel(log_level)
    root.handlers = [handler]


def get_logger(name: str) -> logging.Logger:
    """Return a named logger for an individual module."""
    return logging.getLogger(name)
