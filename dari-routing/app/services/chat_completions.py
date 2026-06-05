"""Chat completion orchestration for OpenAI-compatible ingress."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Protocol

from app.adapters.ingress_openai_chat import normalize_chat_completion_request
from app.core.chat_feature_policy import validate_model_feature_support
from app.core.errors import (
    RequestLimitError,
    RouteSelectionError,
    UnsupportedRequestFieldError,
)
from app.core.field_policy import validate_chat_completion_fields
from app.core.pi_executor import PiExecutionRequest, ProviderExecutionError
from app.core.request_limits import (
    DEFAULT_REQUEST_LIMITS,
    RequestLimitConfig,
    validate_chat_completion_request_limits,
)
from app.core.route_selector import select_route
from app.schemas.openai_chat import ChatCompletionRequest


class ChatExecutor(Protocol):
    """Executor interface used by chat completion orchestration."""

    async def complete(self, request: PiExecutionRequest) -> dict[str, object]:
        """Return a final Pi assistant message."""

    def stream_events(
        self,
        request: PiExecutionRequest,
    ) -> AsyncIterator[dict[str, object]]:
        """Return an async iterator of Pi assistant events."""


@dataclass(frozen=True, slots=True)
class ChatCompletionErrorResult:
    """OpenAI-compatible request error returned by orchestration."""

    status_code: int
    message: str
    error_type: str
    param: str | None
    code: str
    selected_model: str | None = None
    metadata: dict[str, object] | None = None


@dataclass(frozen=True, slots=True)
class BufferedChatCompletionResult:
    """Non-streaming provider response."""

    request_id: str
    model: str
    message: dict[str, object]


@dataclass(frozen=True, slots=True)
class StreamingChatCompletionResult:
    """Streaming provider response."""

    request_id: str
    model: str
    events: AsyncIterator[dict[str, object]]
    include_usage: bool


ChatCompletionResult = (
    ChatCompletionErrorResult
    | BufferedChatCompletionResult
    | StreamingChatCompletionResult
)

class ChatCompletionService:
    """Coordinate validation, routing, and provider execution."""

    def __init__(
        self,
        executor: ChatExecutor,
        request_limits: RequestLimitConfig = DEFAULT_REQUEST_LIMITS,
    ) -> None:
        self._executor = executor
        self._request_limits = request_limits

    async def create(
        self,
        payload: ChatCompletionRequest,
        *,
        request_id: str,
        provider_api_key: str | None,
    ) -> ChatCompletionResult:
        """Create a chat completion result without binding to HTTP response types."""
        try:
            validate_chat_completion_request_limits(payload, self._request_limits)
            validate_chat_completion_fields(payload)
        except RequestLimitError as exc:
            return ChatCompletionErrorResult(
                status_code=413,
                message=exc.message,
                error_type="invalid_request_error",
                param=exc.field,
                code=exc.code,
            )
        except UnsupportedRequestFieldError as exc:
            return ChatCompletionErrorResult(
                status_code=400,
                message=exc.message,
                error_type="invalid_request_error",
                param=exc.field,
                code=exc.code,
            )

        normalized_request = normalize_chat_completion_request(
            payload,
            request_id=request_id,
        )
        try:
            route_decision = select_route(normalized_request)
        except RouteSelectionError as exc:
            return ChatCompletionErrorResult(
                status_code=400,
                message=exc.message,
                error_type="invalid_request_error",
                param=exc.param,
                code=exc.code,
            )

        if (
            route_decision.kind != "direct"
            or route_decision.selected_model is None
            or route_decision.resolved_model is None
        ):
            return ChatCompletionErrorResult(
                status_code=501,
                message="Routing-model selection is not wired yet.",
                error_type="server_error",
                param="routing",
                code="routing_model_not_configured",
            )

        image_param = _first_image_param(payload)
        if (
            image_param is not None
            and "image" not in route_decision.resolved_model.input
        ):
            return ChatCompletionErrorResult(
                status_code=400,
                message=f"`{route_decision.selected_model}` does not support image input.",
                error_type="invalid_request_error",
                param=image_param,
                code="unsupported_model_input",
            )

        reasoning_error = _reasoning_error(
            route_decision.selected_model,
            route_decision.resolved_model.reasoning_levels,
            normalized_request.reasoning_effort,
        )
        if reasoning_error is not None:
            return reasoning_error

        try:
            validate_model_feature_support(
                normalized_request,
                route_decision.resolved_model,
            )
        except UnsupportedRequestFieldError as exc:
            return ChatCompletionErrorResult(
                status_code=400,
                message=exc.message,
                error_type="invalid_request_error",
                param=exc.field,
                code=exc.code,
            )

        if not provider_api_key or not provider_api_key.strip():
            return ChatCompletionErrorResult(
                status_code=400,
                message="`X-Dari-Provider-Api-Key` is required for BYOK provider execution.",
                error_type="invalid_request_error",
                param="X-Dari-Provider-Api-Key",
                code="missing_provider_api_key",
            )

        execution_request = PiExecutionRequest(
            request=normalized_request,
            selected_model=route_decision.resolved_model,
            provider_api_key=provider_api_key,
        )

        if normalized_request.response_mode == "stream":
            return StreamingChatCompletionResult(
                request_id=normalized_request.request_id,
                model=route_decision.selected_model,
                events=self._executor.stream_events(execution_request),
                include_usage=normalized_request.stream_include_usage,
            )

        try:
            message = await self._executor.complete(execution_request)
        except ProviderExecutionError as exc:
            return self._provider_error(
                exc.message,
                selected_model=route_decision.selected_model,
                code=exc.code,
                status_code=exc.status_code,
                error_type=exc.error_type,
                metadata=exc.metadata,
            )
        except RuntimeError:
            return self._provider_error(
                "Provider request failed.",
                selected_model=route_decision.selected_model,
            )

        if message.get("stopReason") == "error":
            return self._provider_error(
                "Provider request failed.",
                selected_model=route_decision.selected_model,
            )

        return BufferedChatCompletionResult(
            request_id=normalized_request.request_id,
            model=route_decision.selected_model,
            message=message,
        )

    def _provider_error(
        self,
        message: str,
        *,
        selected_model: str,
        code: str = "provider_execution_failed",
        status_code: int = 502,
        error_type: str = "server_error",
        metadata: dict[str, object] | None = None,
    ) -> ChatCompletionErrorResult:
        return ChatCompletionErrorResult(
            status_code=status_code,
            message=message,
            error_type=error_type,
            param=None,
            code=code,
            selected_model=selected_model,
            metadata=metadata,
        )


def _first_image_param(payload: ChatCompletionRequest) -> str | None:
    for message_index, message in enumerate(payload.messages):
        if isinstance(message.content, str) or message.content is None:
            continue
        for part_index, part in enumerate(message.content):
            if part.get("type") == "image_url":
                return f"messages[{message_index}].content[{part_index}]"
    return None


def _reasoning_error(
    model_id: str,
    supported_levels: tuple[str, ...],
    requested_effort: str | None,
) -> ChatCompletionErrorResult | None:
    public_supported_levels = tuple(
        level for level in supported_levels if level != "off"
    )
    if requested_effort is not None and requested_effort not in supported_levels:
        return ChatCompletionErrorResult(
            status_code=400,
            message=(
                f"`{model_id}` does not support reasoning_effort "
                f"`{requested_effort}`. Supported values: "
                f"{_format_supported_reasoning(public_supported_levels)}."
            ),
            error_type="invalid_request_error",
            param="reasoning_effort",
            code="unsupported_reasoning_effort",
        )

    if requested_effort is None and "off" not in supported_levels:
        return ChatCompletionErrorResult(
            status_code=400,
            message=(
                f"`{model_id}` requires `reasoning_effort`. Supported values: "
                f"{_format_supported_reasoning(public_supported_levels)}."
            ),
            error_type="invalid_request_error",
            param="reasoning_effort",
            code="missing_required_reasoning_effort",
        )

    return None


def _format_supported_reasoning(levels: tuple[str, ...]) -> str:
    if not levels:
        return "none"
    return ", ".join(levels)
