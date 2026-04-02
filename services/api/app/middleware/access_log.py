"""Structured request logging middleware."""

from __future__ import annotations

import logging
from time import perf_counter

from starlette.types import ASGIApp, Message, Receive, Scope, Send

logger = logging.getLogger("dari.api.access")


class AccessLogMiddleware:
    """Emit one structured log line per completed HTTP request."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        started_at = perf_counter()
        status_code: int | None = None
        path = scope.get("path", "")
        method = scope.get("method", "")
        client = scope.get("client")
        client_ip = client[0] if client else None

        async def send_with_status(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, send_with_status)
        except Exception:
            duration_ms = round((perf_counter() - started_at) * 1000, 2)
            request_id = scope.get("state", {}).get("request_id")
            logger.exception(
                "request.failed",
                extra={
                    "method": method,
                    "path": path,
                    "duration_ms": duration_ms,
                    "client_ip": client_ip,
                    "request_id": request_id,
                },
            )
            raise

        duration_ms = round((perf_counter() - started_at) * 1000, 2)
        request_id = scope.get("state", {}).get("request_id")
        logger.info(
            "request.completed",
            extra={
                "method": method,
                "path": path,
                "status_code": status_code,
                "duration_ms": duration_ms,
                "client_ip": client_ip,
                "request_id": request_id,
            },
        )
