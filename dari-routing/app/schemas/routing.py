"""Internal routing request schemas."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

ResponseMode = Literal["stream", "buffered"]
MessageRole = Literal["system", "user", "assistant", "tool"]
ReasoningEffort = Literal["minimal", "low", "medium", "high", "xhigh"]


@dataclass(frozen=True, slots=True)
class NormalizedMessage:
    """Provider-neutral message shape used by router core."""

    role: MessageRole
    content: str | list[dict[str, object]] | None
    tool_call_id: str | None = None
    tool_calls: tuple[dict[str, object], ...] = ()


@dataclass(frozen=True, slots=True)
class RoutingOptions:
    """Dari-owned model-selection options."""

    router_model: str | None = None
    candidate_models: tuple[str, ...] = ()
    evals: tuple[dict[str, object], ...] = ()


@dataclass(frozen=True, slots=True)
class NormalizedRoutingRequest:
    """Provider-neutral request produced by public ingress adapters."""

    request_id: str
    requested_model: str
    messages: tuple[NormalizedMessage, ...]
    response_mode: ResponseMode
    temperature: float | None = None
    max_tokens: int | None = None
    reasoning_effort: ReasoningEffort | None = None
    stream_include_usage: bool = False
    metadata: dict[str, object] | None = None
    routing: RoutingOptions = field(default_factory=RoutingOptions)
    user: str | None = None
