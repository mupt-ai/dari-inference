"""Exception handlers for consistent API error responses."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import logging
from typing import Optional

import sentry_sdk
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import TimeoutError as PoolTimeoutError

from app.logging import get_request_id

logger = logging.getLogger("dari.api.errors")


def _request_id_for_response(request: Request) -> Optional[str]:
    """Return the request ID for the current request when available."""
    request_id = getattr(request.state, "request_id", None)
    if request_id:
        return request_id
    return get_request_id()


def _make_json_safe(value: object) -> object:
    """Coerce validation details into values that JSONResponse can encode."""
    if value is None or isinstance(value, str | int | float | bool):
        return value
    if isinstance(value, BaseException):
        return str(value)
    if isinstance(value, Mapping):
        return {str(key): _make_json_safe(item) for key, item in value.items()}
    if isinstance(value, Sequence) and not isinstance(value, str | bytes | bytearray):
        return [_make_json_safe(item) for item in value]
    return str(value)


def _validation_errors_for_response(exc: RequestValidationError) -> list[object]:
    """Return request validation details in a stable JSON-safe shape."""
    return [_make_json_safe(error) for error in exc.errors()]


def install_exception_handlers(app: FastAPI) -> None:
    """Register the service-wide exception handlers."""

    @app.exception_handler(HTTPException)
    async def handle_http_exception(
        request: Request, exc: HTTPException
    ) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "detail": exc.detail,
                "request_id": _request_id_for_response(request),
            },
            headers=exc.headers,
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_exception(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content={
                "detail": "Request validation failed",
                "errors": _validation_errors_for_response(exc),
                "request_id": _request_id_for_response(request),
            },
        )

    @app.exception_handler(PoolTimeoutError)
    async def handle_database_pool_timeout(
        request: Request, exc: PoolTimeoutError
    ) -> JSONResponse:
        # Keep checkout overload inside the routing runtime's 5s deadline.
        # Do not leak the connection URL or database exception to clients.
        logger.warning(
            "request.database_pool_exhausted",
            extra={
                "method": request.method,
                "path": request.url.path,
                "request_id": _request_id_for_response(request),
            },
        )
        return JSONResponse(
            status_code=503,
            content={
                "detail": {
                    "code": "database_pool_exhausted",
                    "message": "Service is busy. Retry shortly.",
                },
                "request_id": _request_id_for_response(request),
            },
            headers={"Retry-After": "1"},
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_exception(
        request: Request, exc: Exception
    ) -> JSONResponse:
        request_id = _request_id_for_response(request)
        with sentry_sdk.new_scope() as scope:
            scope.set_tag("request_id", request_id)
            scope.set_context(
                "request",
                {"method": request.method, "path": request.url.path},
            )
            sentry_sdk.capture_exception(exc)
        logger.exception(
            "request.unhandled_exception",
            exc_info=(type(exc), exc, exc.__traceback__),
            extra={
                "method": request.method,
                "path": request.url.path,
                "request_id": request_id,
            },
        )
        return JSONResponse(
            status_code=500,
            content={
                "detail": "Internal server error",
                "request_id": request_id,
            },
        )
