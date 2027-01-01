"""Standardized application logging with request-ID propagation and JSON/text modes."""

from __future__ import annotations

import json
import logging
import sys
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any

from .config import env_str, is_production_env

current_request_id: ContextVar[str] = ContextVar("current_request_id", default="-")

_STANDARD_RECORD_KEYS = frozenset(
    {
        "name",
        "msg",
        "args",
        "levelname",
        "levelno",
        "pathname",
        "filename",
        "module",
        "exc_info",
        "exc_text",
        "stack_info",
        "lineno",
        "funcName",
        "created",
        "msecs",
        "relativeCreated",
        "thread",
        "threadName",
        "processName",
        "process",
        "message",
        "asctime",
        "request_id",
        "taskName",
    }
)

_HANDLER_TAG = "_football_analytics_handler"


class RequestContextFilter(logging.Filter):
    """Attach the active request correlation ID to every log record."""

    def filter(self, record: logging.LogRecord) -> bool:
        if not hasattr(record, "request_id"):
            record.request_id = current_request_id.get()
        return True


class JsonLogFormatter(logging.Formatter):
    """Emit structured single-line JSON logs suited for cloud log aggregators."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "request_id": getattr(record, "request_id", current_request_id.get()),
            "message": record.getMessage(),
        }
        for key, value in record.__dict__.items():
            if key not in _STANDARD_RECORD_KEYS and not key.startswith("_"):
                payload[key] = value
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


class TextLogFormatter(logging.Formatter):
    """Emit concise, readable logs for local development."""

    def format(self, record: logging.LogRecord) -> str:
        ts = datetime.fromtimestamp(record.created, tz=UTC).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )
        req_id = getattr(record, "request_id", current_request_id.get())
        base = (
            f"{ts} {record.levelname:<7} [req={req_id}] "
            f"{record.name}: {record.getMessage()}"
        )
        extras = {
            k: v
            for k, v in record.__dict__.items()
            if k not in _STANDARD_RECORD_KEYS and not k.startswith("_")
        }
        if extras:
            kv = " ".join(f"{k}={v}" for k, v in extras.items())
            base = f"{base} | {kv}"
        if record.exc_info:
            base = f"{base}\n{self.formatException(record.exc_info)}"
        return base


def configure_logging(
    *,
    level: str | None = None,
    log_format: str | None = None,
    force: bool = False,
) -> None:
    """Configure standardized logging for the `football_analytics` package.

    Defaults to JSON output when `APP_ENV=production` and readable text locally.
    Controlled via `LOG_LEVEL` (default `INFO`) and `LOG_FORMAT` (`json` | `text`).
    Idempotent unless `force=True`.
    """
    pkg_logger = logging.getLogger("football_analytics")
    already_configured = any(
        getattr(h, _HANDLER_TAG, False) for h in pkg_logger.handlers
    )
    if already_configured and not force:
        return

    resolved_level_name = (level or env_str("LOG_LEVEL", "INFO")).upper()
    resolved_level = getattr(logging, resolved_level_name, logging.INFO)

    default_fmt = "json" if is_production_env() else "text"
    resolved_fmt = (log_format or env_str("LOG_FORMAT", default_fmt)).lower()
    formatter: logging.Formatter = (
        JsonLogFormatter() if resolved_fmt == "json" else TextLogFormatter()
    )

    if force:
        pkg_logger.handlers = [
            h for h in pkg_logger.handlers if not getattr(h, _HANDLER_TAG, False)
        ]

    handler = logging.StreamHandler(sys.stdout)
    setattr(handler, _HANDLER_TAG, True)
    handler.setFormatter(formatter)
    handler.addFilter(RequestContextFilter())

    pkg_logger.setLevel(resolved_level)
    pkg_logger.addHandler(handler)
    pkg_logger.propagate = False


def get_logger(name: str) -> logging.Logger:
    """Return a package logger with standardized naming."""
    return logging.getLogger(name)
