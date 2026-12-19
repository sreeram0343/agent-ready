"""Centralized logging configuration for AgentReady."""

import logging
import sys
from typing import TextIO

from agentready.core.config import get_settings


def configure_logging(*, stream: TextIO | None = None) -> None:
    """Configure application logging at startup."""

    settings = get_settings()

    # Show detailed logs only when debugging is enabled.
    log_level = logging.DEBUG if settings.debug else logging.INFO

    # HTTP client diagnostics include raw URLs and potentially sensitive headers.
    for library in ("httpx", "httpcore"):
        logging.getLogger(library).setLevel(logging.WARNING)

    # Include timestamp, severity, module name and message.
    log_format = "%(asctime)s | %(levelname)s | %(name)s | %(message)s"

    # CLI callers can reserve stdout for machine-readable results.
    logging.basicConfig(
        level=log_level,
        format=log_format,
        datefmt="%Y-%m-%d %H:%M:%S",
        stream=stream if stream is not None else sys.stdout,
    )


def get_logger(name: str) -> logging.Logger:
    """Return a named logger for an individual module."""

    return logging.getLogger(name)
