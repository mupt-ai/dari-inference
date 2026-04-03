"""Logging helpers for the Dari API service."""

from __future__ import annotations

import json
import logging
from contextvars import ContextVar, Token
from datetime import datetime, timezone
from typing import Optional

from app.settings import Settings

_request_id_context: ContextVar[Optional[str]] = ContextVar(
    "request_id", default=None
)
_DARI_ROOT_HANDLER_ATTR = "_dari_root_handler"

_STANDARD_LOG_RECORD_FIELDS = {
    "args",
    "asctime",
    "created",
    "color_message",
    "exc_info",
    "exc_text",
    "filename",
    "funcName",
    "levelname",
    "levelno",
    "lineno",
    "module",
    "msecs",
    "message",
    "msg",
    "name",
    "pathname",
    "process",
    "processName",
    "relativeCreated",
    "stack_info",
    "taskName",
    "thread",
    "threadName",
}


class JsonFormatter(logging.Formatter):
    """Render logs as a single JSON object per line."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, object] = {
            "timestamp": datetime.fromtimestamp(
                record.created, tz=timezone.utc
            ).isoformat(),
            "severity": record.levelname,
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }

        request_id = get_request_id()
        if request_id:
            payload["request_id"] = request_id

        for key, value in record.__dict__.items():
            if key in _STANDARD_LOG_RECORD_FIELDS or key.startswith("_"):
                continue
            if key == "request_id" and value is None and "request_id" in payload:
                continue
            payload[key] = value

        if record.exc_info:
            payload["exc_info"] = self.formatException(record.exc_info)

        return json.dumps(payload, default=str)


def bind_request_id(request_id: str) -> Token[Optional[str]]:
    """Attach a request ID to the current context."""
    return _request_id_context.set(request_id)


def get_request_id() -> Optional[str]:
    """Return the request ID for the current context, if any."""
    return _request_id_context.get()


def reset_request_id(token: Token[Optional[str]]) -> None:
    """Remove a previously attached request ID from the current context."""
    _request_id_context.reset(token)


def configure_logging(settings: Settings) -> None:
    """Initialize root logging once for the service process."""
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    setattr(handler, _DARI_ROOT_HANDLER_ATTR, True)

    root_logger = logging.getLogger()
    for existing_handler in list(root_logger.handlers):
        if getattr(existing_handler, _DARI_ROOT_HANDLER_ATTR, False):
            root_logger.removeHandler(existing_handler)
    root_logger.addHandler(handler)
    root_logger.setLevel(settings.log_level.upper())

    uvicorn_logger = logging.getLogger("uvicorn")
    uvicorn_logger.handlers.clear()
    uvicorn_logger.propagate = True

    uvicorn_error = logging.getLogger("uvicorn.error")
    uvicorn_error.handlers.clear()
    uvicorn_error.propagate = True

    # Request logging is handled by middleware, not Uvicorn's access logger.
    uvicorn_access = logging.getLogger("uvicorn.access")
    uvicorn_access.handlers.clear()
    uvicorn_access.propagate = False
