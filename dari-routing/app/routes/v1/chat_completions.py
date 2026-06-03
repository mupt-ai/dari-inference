"""OpenAI-compatible chat completions routes."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Protocol

from fastapi import APIRouter, Request, status
from fastapi.responses import JSONResponse, Response, StreamingResponse

from app.adapters.egress_openai_chat import (
    chat_completion_response,
    chat_completion_sse_events,
)
from app.adapters.ingress_openai_chat import normalize_chat_completion_request
from app.core.errors import RouteSelectionError, UnsupportedRequestFieldError
from app.core.field_policy import validate_chat_completion_fields
from app.core.pi_executor import PiExecutionRequest
from app.core.route_selector import select_route
from app.schemas.openai_chat import ChatCompletionRequest
from app.schemas.openai_errors import build_error_response

router = APIRouter(tags=["chat"])


class ChatExecutor(Protocol):
    """Executor interface used by chat routes."""

    async def complete(self, request: PiExecutionRequest) -> dict[str, object]:
        """Return a final Pi assistant message."""

    def stream_events(
        self,
        request: PiExecutionRequest,
    ) -> AsyncIterator[dict[str, object]]:
        """Return an async iterator of Pi assistant events."""


@router.post("/chat/completions")
async def create_chat_completion(
    payload: ChatCompletionRequest,
    request: Request,
) -> Response:
    """Create an OpenAI-compatible chat completion through pi-ai."""
    request_id = getattr(request.state, "request_id", None)
    try:
        validate_chat_completion_fields(payload)
    except UnsupportedRequestFieldError as exc:
        return JSONResponse(
            status_code=status.HTTP_400_BAD_REQUEST,
            content=build_error_response(
                message=exc.message,
                error_type="invalid_request_error",
                param=exc.field,
                code=exc.code,
            ),
        )

    normalized_request = normalize_chat_completion_request(
        payload,
        request_id=request_id or "",
    )
    try:
        route_decision = select_route(normalized_request)
    except RouteSelectionError as exc:
        return JSONResponse(
            status_code=status.HTTP_400_BAD_REQUEST,
            content=build_error_response(
                message=exc.message,
                error_type="invalid_request_error",
                param=exc.param,
                code=exc.code,
            ),
        )

    if (
        route_decision.kind != "direct"
        or route_decision.selected_model is None
        or route_decision.resolved_model is None
    ):
        return JSONResponse(
            status_code=status.HTTP_501_NOT_IMPLEMENTED,
            content=build_error_response(
                message="Routing-model selection is not wired yet.",
                error_type="server_error",
                param="routing",
                code="routing_model_not_configured",
                request_id=request_id,
            ),
        )

    execution_request = PiExecutionRequest(
        request=normalized_request,
        selected_model=route_decision.resolved_model,
        provider_api_key=request.headers.get("X-Dari-Provider-Api-Key"),
    )
    executor = _executor(request)

    if normalized_request.response_mode == "stream":
        return StreamingResponse(
            chat_completion_sse_events(
                request_id=normalized_request.request_id,
                model=route_decision.selected_model,
                events=executor.stream_events(execution_request),
                include_usage=normalized_request.stream_include_usage,
            ),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
            },
        )

    try:
        message = await executor.complete(execution_request)
    except RuntimeError as exc:
        return _provider_error_response(str(exc), request_id)

    if message.get("stopReason") == "error":
        return _provider_error_response(
            str(message.get("errorMessage") or "Provider execution failed."),
            request_id,
        )

    return JSONResponse(
        status_code=status.HTTP_200_OK,
        content=chat_completion_response(
            request_id=normalized_request.request_id,
            model=route_decision.selected_model,
            message=message,
        ),
    )


def _executor(request: Request) -> ChatExecutor:
    return request.app.state.pi_chat_executor


def _provider_error_response(message: str, request_id: str | None) -> JSONResponse:
    return JSONResponse(
        status_code=status.HTTP_502_BAD_GATEWAY,
        content=build_error_response(
            message=message,
            error_type="server_error",
            param=None,
            code="provider_execution_failed",
            request_id=request_id,
        ),
    )
