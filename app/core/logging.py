"""
app/core/logging.py
--------------------
Structured logging configuration for the application.

Uses Python's standard `logging` module with a JSON-friendly format in
production and a human-readable format during local development.
All other modules should call `get_logger(__name__)` — never configure
logging themselves.
"""

from __future__ import annotations

import logging
import sys
from typing import Optional


# ---------------------------------------------------------------------------
# Format strings
# ---------------------------------------------------------------------------
_DEV_FORMAT = (
    "%(asctime)s | %(levelname)-8s | %(name)s:%(lineno)d | %(message)s"
)
_PROD_FORMAT = (
    '{"time": "%(asctime)s", "level": "%(levelname)s", '
    '"logger": "%(name)s", "line": %(lineno)d, "message": "%(message)s"}'
)


def configure_logging(debug: bool = False) -> None:
    """
    Configure root logger.  Call this exactly once at application startup
    (inside the FastAPI lifespan handler).

    Parameters
    ----------
    debug:
        When True, use the human-readable dev format and set level to DEBUG.
        When False (production), use the JSON format and set level to INFO.
    """
    level = logging.DEBUG if debug else logging.INFO
    fmt = _DEV_FORMAT if debug else _PROD_FORMAT

    handler = logging.StreamHandler(sys.stdout)
    handler.setLevel(level)
    handler.setFormatter(logging.Formatter(fmt, datefmt="%Y-%m-%dT%H:%M:%S"))

    root = logging.getLogger()
    root.setLevel(level)
    # Remove any pre-existing handlers to avoid duplicate log lines when
    # uvicorn's --reload flag re-imports the module.
    root.handlers.clear()
    root.addHandler(handler)

    # Quieten noisy third-party loggers that would clutter the output.
    for noisy in ("httpx", "httpcore", "uvicorn.access"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def get_logger(name: Optional[str] = None) -> logging.Logger:
    """
    Return a named logger.

    Usage::

        from app.core.logging import get_logger
        logger = get_logger(__name__)
        logger.info("Something happened", extra={"key": "value"})
    """
    return logging.getLogger(name or __name__)
