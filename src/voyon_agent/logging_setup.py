"""Structured JSON logging with thread-level correlation.

Initialise once in entry points (CLI / FastAPI lifespan).
Every log record carries a ``thread_id`` so a single conversation
can be reconstructed from logs.
"""

from __future__ import annotations

import json
import logging
import sys
from datetime import datetime, timezone
from typing import Any


class _JsonFormatter(logging.Formatter):
    """Emit one JSON object per log line — machine-parseable, grep-friendly."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        # Attach correlation fields if present on the record
        for field in ("thread_id", "intent", "selected_tool", "request_id"):
            value = getattr(record, field, None)
            if value is not None:
                payload[field] = value
        if record.exc_info and record.exc_info[1]:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


def setup_logging(level: str = "INFO", thread_id: str | None = None) -> None:
    """Configure root logger with JSON output to stderr.

    Parameters
    ----------
    level:
        Log level name (DEBUG, INFO, WARNING, ERROR, CRITICAL).
    thread_id:
        Default conversation/thread ID to attach to all records.
    """
    root = logging.getLogger()
    root.setLevel(level.upper())

    # Avoid duplicate handlers on repeated calls
    if any(isinstance(h, logging.StreamHandler) and isinstance(h.formatter, _JsonFormatter) for h in root.handlers):
        return

    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(_JsonFormatter())
    root.addHandler(handler)

    # Inject default thread_id via a filter
    if thread_id:

        class _ThreadIdFilter(logging.Filter):
            def filter(self, record: logging.LogRecord) -> bool:
                if not hasattr(record, "thread_id"):
                    record.thread_id = thread_id  # type: ignore[attr-defined]
                return True

        root.addFilter(_ThreadIdFilter())


def get_logger(name: str) -> logging.Logger:
    """Return a named logger. Use throughout the codebase instead of ``print``."""
    return logging.getLogger(name)
