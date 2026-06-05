"""OpenAI-compatible chat completions routes."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.egress_openai_chat import (
    chat_completion_response,
    chat_completion_sse_events,
)
from app.dependencies import get_app_settings
from app.schemas.openai_chat import ChatCompletionRequest
from app.schemas.openai_errors import build_error_response
from app.services.generations import RoutingGenerationRecorder
from app.services.chat_completions import (
    ChatExecutor,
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


def _executor(request: Request) -> ChatExecutor:
    return request.app.state.pi_chat_executor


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
    return TrackedChatCompletionService(
        chat_service=ChatCompletionService(
            _executor(request),
            request_limits=settings.request_limit_config(),
            selector_provider_api_key=settings.routing_selector_provider_api_key,
        ),
        key_service=_routing_key_service(request),
        generation_recorder=_generation_recorder(request),
        session_factory=_db_session_factory(request)
        if settings.routing_auth_required
        else None,
        auth_required=settings.routing_auth_required,
    )


def _generation_headers(generation_id: str | None) -> dict[str, str]:
    return {} if generation_id is None else {"X-Generation-Id": generation_id}


def _error_headers(result: ChatCompletionErrorResult) -> dict[str, str]:
    if result.code == "invalid_api_key":
        return {"WWW-Authenticate": "Bearer"}
    return {}


def _db_session_factory(request: Request) -> async_sessionmaker[AsyncSession]:
    factory = getattr(request.app.state, "db_session_factory", None)
    if not isinstance(factory, async_sessionmaker):
        raise RuntimeError("Database session factory is not configured.")
    return factory


def _routing_key_service(request: Request) -> RoutingApiKeyService:
    service = getattr(request.app.state, "routing_api_key_service", None)
    if not isinstance(service, RoutingApiKeyService):
        raise RuntimeError("Routing API key service is not configured.")
    return service


def _generation_recorder(request: Request) -> RoutingGenerationRecorder:
    recorder = getattr(request.app.state, "routing_generation_recorder", None)
    if not isinstance(recorder, RoutingGenerationRecorder):
        raise RuntimeError("Routing generation recorder is not configured.")
    return recorder
