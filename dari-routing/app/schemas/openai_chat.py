"""OpenAI-compatible chat completion request schemas."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class ChatMessage(BaseModel):
    """Loose OpenAI-compatible chat message accepted at ingress."""

    model_config = ConfigDict(extra="allow")

    role: Literal["system", "user", "assistant", "tool"]
    content: str | list[dict[str, object]] | None = None
    name: str | None = None
    tool_call_id: str | None = None
    tool_calls: list[dict[str, object]] | None = None


class RoutingRequestOptions(BaseModel):
    """Dari-owned routing-model options accepted by chat ingress."""

    model_config = ConfigDict(extra="forbid")

    router_model: str | None = Field(default=None, min_length=1)
    candidate_models: list[str] = Field(default_factory=list)
    evals: list[dict[str, object]] = Field(default_factory=list)


class ChatCompletionRequest(BaseModel):
    """OpenAI-compatible chat completion request subset."""

    model_config = ConfigDict(extra="allow")

    model: str = Field(min_length=1)
    messages: list[ChatMessage] = Field(min_length=1)
    stream: bool = False
    temperature: float | None = Field(default=None, ge=0)
    metadata: dict[str, object] | None = None
    routing: RoutingRequestOptions | None = None
    user: str | None = None
