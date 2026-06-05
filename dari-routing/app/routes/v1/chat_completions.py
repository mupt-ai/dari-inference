"""OpenAI-compatible chat completions routes."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.adapters.egress_openai_chat import (
    chat_completion_response,
    chat_completion_sse_events,
)
from app.dependencies import get_app_settings
from app.schemas.openai_chat import ChatCompletionRequest
from app.schemas.openai_errors import build_error_response
from app.services.generations import RoutingGenerationRecorder
from app.services.chat_completions import (
    ChatCompletionErrorResult,
    ChatCompletionService,
)
from app.services.routing_keys import RoutingApiKeyService
from app.services.tracked_chat_completions import (
    TrackedChatCompletionService,
    TrackedStreamingChatCompletionResult,
)

router = APIRouter(tags=["chat"])


@router.post("/chat/completions")
async def create_chat_completion(
    payload: ChatCompletionRequest,
    request: Request,
) -> Response:
    """Create an OpenAI-compatible chat completion through pi-ai."""
    request_id = str(getattr(request.state, "request_id", "") or "")
    result = await _tracked_service(request).create(
        payload,
        request_id=request_id,
        authorization_header=request.headers.get("Authorization"),
        provider_api_key=request.headers.get("X-Dari-Provider-Api-Key"),
    )

    if isinstance(result, ChatCompletionErrorResult):
        return _error_response(result, request_id)

    if isinstance(result, TrackedStreamingChatCompletionResult):
        return _streaming_response(result)

    return JSONResponse(
        status_code=200,
        content=chat_completion_response(
            request_id=result.request_id,
            model=result.model,
            message=result.message,
        ),
        headers=_generation_headers(result.generation_id),
    )


def _streaming_response(
    result: TrackedStreamingChatCompletionResult,
) -> StreamingResponse:
    return StreamingResponse(
        chat_completion_sse_events(
            request_id=result.request_id,
            model=result.model,
            events=result.events,
            include_usage=result.include_usage,
        ),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            **_generation_headers(result.generation_id),
        },
    )


def _error_response(
    result: ChatCompletionErrorResult,
    request_id: str,
) -> JSONResponse:
    return JSONResponse(
        status_code=result.status_code,
        content=build_error_response(
            message=result.message,
            error_type=result.error_type,
            param=result.param,
            code=result.code,
            request_id=request_id,
            metadata=result.metadata,
        ),
        headers=_error_headers(result),
    )


def _tracked_service(request: Request) -> TrackedChatCompletionService:
    settings = get_app_settings(request)
    key_service = getattr(request.app.state, "routing_api_key_service", None)
    if not isinstance(key_service, RoutingApiKeyService):
        raise RuntimeError("Routing API key service is not configured.")
    generation_recorder = getattr(
        request.app.state, "routing_generation_recorder", None
    )
    if not isinstance(generation_recorder, RoutingGenerationRecorder):
        raise RuntimeError("Routing generation recorder is not configured.")

    session_factory = None
    if settings.routing_auth_required:
        configured_factory = getattr(request.app.state, "db_session_factory", None)
        if not isinstance(configured_factory, async_sessionmaker):
            raise RuntimeError("Database session factory is not configured.")
        session_factory = configured_factory

    return TrackedChatCompletionService(
        chat_service=ChatCompletionService(
            request.app.state.pi_chat_executor,
            request_limits=settings.request_limit_config(),
            selector_provider_api_key=settings.routing_selector_provider_api_key,
        ),
        key_service=key_service,
        generation_recorder=generation_recorder,
        session_factory=session_factory,
        auth_required=settings.routing_auth_required,
    )


def _generation_headers(generation_id: str | None) -> dict[str, str]:
    return {} if generation_id is None else {"X-Generation-Id": generation_id}


def _error_headers(result: ChatCompletionErrorResult) -> dict[str, str]:
    if result.code == "invalid_api_key":
        return {"WWW-Authenticate": "Bearer"}
    return {}
