"""Chat completion orchestration for OpenAI-compatible ingress."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from time import monotonic
from typing import Protocol

from app.adapters.ingress_openai_chat import normalize_chat_completion_request
from app.core.chat_feature_policy import model_feature_support_error
from app.core.errors import (
    RequestLimitError,
    RouteSelectionError,
    UnsupportedRequestFieldError,
)
from app.core.field_policy import validate_chat_completion_fields
from app.core.model_registry import ResolvedModel
from app.core.pi_executor import PiExecutionRequest, ProviderExecutionError
from app.core.request_limits import (
    DEFAULT_REQUEST_LIMITS,
    RequestLimitConfig,
    validate_chat_completion_request_limits,
)
from app.core.route_selector import RouteDecision, select_route
from app.schemas.openai_chat import ChatCompletionRequest
from app.schemas.routing import NormalizedRoutingRequest, RoutingSelectionMetadata
from app.services.routing_selector import RoutingSelector, RoutingSelectorError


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
    routing_selection: RoutingSelectionMetadata | None = None
    execution_started_at: float | None = None


@dataclass(frozen=True, slots=True)
class BufferedChatCompletionResult:
    """Non-streaming provider response."""

    request_id: str
    model: str
    message: dict[str, object]
    routing_selection: RoutingSelectionMetadata | None = None
    execution_started_at: float | None = None


@dataclass(frozen=True, slots=True)
class StreamingChatCompletionResult:
    """Streaming provider response."""

    request_id: str
    model: str
    events: AsyncIterator[dict[str, object]]
    include_usage: bool
    routing_selection: RoutingSelectionMetadata | None = None
    execution_started_at: float | None = None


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
        *,
        selector_provider_api_key: str | None = None,
    ) -> None:
        self._executor = executor
        self._request_limits = request_limits
        self._routing_selector = RoutingSelector(
            executor=executor,
            selector_provider_api_key=selector_provider_api_key,
        )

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

        if route_decision.kind == "routing_model":
            return await self._create_routed_completion(
                normalized_request,
                payload=payload,
                route_decision=route_decision,
                provider_api_key=provider_api_key,
            )

        if (
            route_decision.selected_model is None
            or route_decision.resolved_model is None
        ):
            return ChatCompletionErrorResult(
                status_code=500,
                message="Route selection did not produce a concrete model.",
                error_type="server_error",
                param="model",
                code="route_selection_failed",
            )

        return await self._execute_model(
            normalized_request,
            payload=payload,
            selected_model=route_decision.resolved_model,
            provider_api_key=provider_api_key,
            routing_selection=None,
        )

    async def _create_routed_completion(
        self,
        normalized_request: NormalizedRoutingRequest,
        *,
        payload: ChatCompletionRequest,
        route_decision: RouteDecision,
        provider_api_key: str | None,
    ) -> ChatCompletionResult:
        if route_decision.virtual_routing_model is None:
            return ChatCompletionErrorResult(
                status_code=500,
                message="Routing route did not include a virtual routing model.",
                error_type="server_error",
                param="model",
                code="route_selection_failed",
            )

        compatible_candidates = self._compatible_candidates(
            normalized_request,
            payload=payload,
            candidates=route_decision.candidate_models,
        )
        if not compatible_candidates:
            return ChatCompletionErrorResult(
                status_code=400,
                message="No candidate model can satisfy the requested fields.",
                error_type="invalid_request_error",
                param="routing.candidate_models",
                code="no_compatible_candidate_models",
            )

        if not provider_api_key or not provider_api_key.strip():
            return _missing_provider_key_error()

        try:
            selection = await self._routing_selector.select(
                normalized_request,
                virtual_model=route_decision.virtual_routing_model,
                candidates=compatible_candidates,
            )
        except RoutingSelectorError as exc:
            return ChatCompletionErrorResult(
                status_code=exc.status_code,
                message=exc.message,
                error_type=(
                    "invalid_request_error" if exc.status_code < 500 else "server_error"
                ),
                param=exc.param,
                code=exc.code,
            )
        except RouteSelectionError as exc:
            return ChatCompletionErrorResult(
                status_code=400,
                message=exc.message,
                error_type="invalid_request_error",
                param=exc.param,
                code=exc.code,
            )
        except RuntimeError:
            return ChatCompletionErrorResult(
                status_code=502,
                message="Routing selector execution failed.",
                error_type="server_error",
                param="routing",
                code="routing_selector_failed",
            )

        return await self._execute_model(
            normalized_request,
            payload=payload,
            selected_model=selection.selected_model,
            provider_api_key=provider_api_key,
            routing_selection=selection.metadata,
        )

    async def _execute_model(
        self,
        normalized_request: NormalizedRoutingRequest,
        *,
        payload: ChatCompletionRequest,
        selected_model: ResolvedModel,
        provider_api_key: str | None,
        routing_selection: RoutingSelectionMetadata | None,
    ) -> ChatCompletionResult:
        compatibility_error = self._model_compatibility_error(
            normalized_request,
            payload=payload,
            model=selected_model,
        )
        if compatibility_error is not None:
            return compatibility_error
        if not provider_api_key or not provider_api_key.strip():
            return _missing_provider_key_error()

        execution_request = PiExecutionRequest(
            request=normalized_request,
            selected_model=selected_model,
            provider_api_key=provider_api_key,
        )
        execution_started_at = monotonic()

        if normalized_request.response_mode == "stream":
            return StreamingChatCompletionResult(
                request_id=normalized_request.request_id,
                model=selected_model.public_id,
                events=self._executor.stream_events(execution_request),
                include_usage=normalized_request.stream_include_usage,
                routing_selection=routing_selection,
                execution_started_at=execution_started_at,
            )

        try:
            message = await self._executor.complete(execution_request)
        except ProviderExecutionError as exc:
            return self._provider_error(
                "Provider execution failed.",
                selected_model=selected_model.public_id,
                code=exc.code,
                status_code=exc.status_code,
                error_type=exc.error_type,
                metadata=exc.metadata,
                routing_selection=routing_selection,
                execution_started_at=execution_started_at,
            )
        except RuntimeError:
            return self._provider_error(
                "Provider execution failed.",
                selected_model=selected_model.public_id,
                routing_selection=routing_selection,
                execution_started_at=execution_started_at,
            )

        if message.get("stopReason") == "error":
            return self._provider_error(
                "Provider execution failed.",
                selected_model=selected_model.public_id,
                routing_selection=routing_selection,
                execution_started_at=execution_started_at,
            )

        return BufferedChatCompletionResult(
            request_id=normalized_request.request_id,
            model=selected_model.public_id,
            message=message,
            routing_selection=routing_selection,
            execution_started_at=execution_started_at,
        )

    def _compatible_candidates(
        self,
        normalized_request: NormalizedRoutingRequest,
        *,
        payload: ChatCompletionRequest,
        candidates: tuple[ResolvedModel, ...],
    ) -> tuple[ResolvedModel, ...]:
        compatible: list[ResolvedModel] = []
        seen: set[str] = set()
        for candidate in candidates:
            if candidate.public_id in seen:
                continue
            seen.add(candidate.public_id)
            if (
                self._model_compatibility_error(
                    normalized_request,
                    payload=payload,
                    model=candidate,
                )
                is None
            ):
                compatible.append(candidate)
        return tuple(compatible)

    def _model_compatibility_error(
        self,
        normalized_request: NormalizedRoutingRequest,
        *,
        payload: ChatCompletionRequest,
        model: ResolvedModel,
    ) -> ChatCompletionErrorResult | None:
        image_param = _first_image_param(payload)
        if image_param is not None and "image" not in model.input:
            return ChatCompletionErrorResult(
                status_code=400,
                message=f"`{model.public_id}` does not support image input.",
                error_type="invalid_request_error",
                param=image_param,
                code="unsupported_model_input",
            )

        reasoning_error = _reasoning_error(
            model.public_id,
            model.reasoning_levels,
            normalized_request.reasoning_effort,
        )
        if reasoning_error is not None:
            return reasoning_error

        feature_error = model_feature_support_error(normalized_request, model)
        if feature_error is not None:
            return ChatCompletionErrorResult(
                status_code=400,
                message=feature_error.message,
                error_type="invalid_request_error",
                param=feature_error.field,
                code=feature_error.code,
            )
        return None

    def _provider_error(
        self,
        message: str,
        *,
        selected_model: str,
        code: str = "provider_execution_failed",
        status_code: int = 502,
        error_type: str = "server_error",
        metadata: dict[str, object] | None = None,
        routing_selection: RoutingSelectionMetadata | None,
        execution_started_at: float,
    ) -> ChatCompletionErrorResult:
        del message
        return ChatCompletionErrorResult(
            status_code=status_code,
            message="Provider execution failed.",
            error_type=error_type,
            param=None,
            code=code,
            selected_model=selected_model,
            metadata=metadata,
            routing_selection=routing_selection,
            execution_started_at=execution_started_at,
        )


def _first_image_param(payload: ChatCompletionRequest) -> str | None:
    for message_index, message in enumerate(payload.messages):
        if isinstance(message.content, str) or message.content is None:
            continue
        for part_index, part in enumerate(message.content):
            if part.get("type") == "image_url":
                return f"messages[{message_index}].content[{part_index}]"
    return None


def _missing_provider_key_error() -> ChatCompletionErrorResult:
    return ChatCompletionErrorResult(
        status_code=400,
        message="`X-Dari-Provider-Api-Key` is required for BYOK provider execution.",
        error_type="invalid_request_error",
        param="X-Dari-Provider-Api-Key",
        code="missing_provider_api_key",
    )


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
