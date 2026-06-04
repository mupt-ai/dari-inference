"""Translate OpenAI-compatible chat requests into router-core requests."""

from __future__ import annotations

from app.schemas.openai_chat import ChatCompletionRequest, RoutingRequestOptions
from app.schemas.routing import (
    NormalizedMessage,
    NormalizedRoutingRequest,
    ResponseMode,
    RoutingOptions,
)


def normalize_chat_completion_request(
    payload: ChatCompletionRequest,
    *,
    request_id: str,
) -> NormalizedRoutingRequest:
    """Translate an OpenAI-compatible request into the internal router shape."""
    return NormalizedRoutingRequest(
        request_id=request_id,
        requested_model=payload.model,
        messages=tuple(
            NormalizedMessage(
                role=message.role,
                content=message.content,
                tool_call_id=message.tool_call_id,
                tool_calls=tuple(message.tool_calls or ()),
            )
            for message in payload.messages
        ),
        response_mode=_response_mode(payload.stream),
        temperature=payload.temperature,
        max_tokens=payload.max_completion_tokens or payload.max_tokens,
        reasoning_effort=payload.reasoning_effort,
        stream_include_usage=(
            False
            if payload.stream_options is None
            else payload.stream_options.include_usage
        ),
        metadata=payload.metadata,
        routing=_parse_routing_options(payload.routing),
        user=payload.user,
    )


def _response_mode(stream: bool) -> ResponseMode:
    return "stream" if stream else "buffered"


def _parse_routing_options(value: RoutingRequestOptions | None) -> RoutingOptions:
    if value is None:
        return RoutingOptions()

    return RoutingOptions(
        router_model=value.router_model,
        candidate_models=tuple(value.candidate_models),
        evals=tuple(value.evals),
    )
