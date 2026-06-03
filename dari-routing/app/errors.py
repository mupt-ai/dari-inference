"""HTTP error handling for OpenAI-compatible routing responses."""

from __future__ import annotations

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.schemas.openai_errors import build_error_response


def install_exception_handlers(app: FastAPI) -> None:
    """Install service-wide exception handlers."""

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        request: Request,
        exc: RequestValidationError,
    ) -> JSONResponse:
        request_id = getattr(request.state, "request_id", None)
        error = exc.errors()[0] if exc.errors() else {}
        param = _validation_param(error.get("loc"))
        return JSONResponse(
            status_code=status.HTTP_400_BAD_REQUEST,
            content=build_error_response(
                message=_validation_message(error),
                error_type="invalid_request_error",
                param=param,
                code="invalid_request",
                request_id=request_id,
            ),
        )


def _validation_param(location: object) -> str | None:
    if not isinstance(location, tuple) or not location:
        return None
    parts = [str(part) for part in location if part != "body"]
    return ".".join(parts) if parts else None


def _validation_message(error: dict[str, object]) -> str:
    message = error.get("msg")
    if isinstance(message, str) and message:
        return message
    return "Invalid request body."
