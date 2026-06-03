"""OpenAI-compatible chat completions routes."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

from app.adapters.egress_openai_chat import (
    chat_completion_response,
    chat_completion_sse_events,
)
from app.schemas.openai_chat import ChatCompletionRequest
from app.schemas.openai_errors import build_error_response
from app.services.chat_completions import (
    ChatExecutor,
    ChatCompletionErrorResult,
    ChatCompletionService,
    StreamingChatCompletionResult,
)

router = APIRouter(tags=["chat"])


@router.post("/chat/completions")
async def create_chat_completion(
    payload: ChatCompletionRequest,
    request: Request,
) -> Response:
    """Create an OpenAI-compatible chat completion through pi-ai."""
    request_id = str(getattr(request.state, "request_id", "") or "")
    service = ChatCompletionService(_executor(request))
    result = await service.create(
        payload,
        request_id=request_id,
        provider_api_key=request.headers.get("X-Dari-Provider-Api-Key"),
    )

    if isinstance(result, ChatCompletionErrorResult):
        return _error_response(result, request_id)

    if isinstance(result, StreamingChatCompletionResult):
        return _streaming_response(result)

    return JSONResponse(
        status_code=200,
        content=chat_completion_response(
            request_id=result.request_id,
            model=result.model,
            message=result.message,
        ),
    )


def _executor(request: Request) -> ChatExecutor:
    return request.app.state.pi_chat_executor


def _streaming_response(result: StreamingChatCompletionResult) -> StreamingResponse:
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
        ),
    )
