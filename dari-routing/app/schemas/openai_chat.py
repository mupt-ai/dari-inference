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

    candidate_models: list[str] = Field(default_factory=list)
    instructions: str | None = Field(default=None, max_length=4000)


class StreamOptions(BaseModel):
    """OpenAI-compatible stream options accepted by chat ingress."""

    model_config = ConfigDict(extra="forbid")

    include_usage: bool = False


class ChatCompletionRequest(BaseModel):
    """OpenAI-compatible chat completion request subset."""

    model_config = ConfigDict(extra="allow")

    model: str = Field(min_length=1)
    messages: list[ChatMessage] = Field(min_length=1)
    stream: bool = False
    temperature: float | None = Field(default=None, ge=0)
    top_p: float | None = Field(default=None, ge=0, le=1)
    frequency_penalty: float | None = Field(default=None, ge=-2, le=2)
    max_tokens: int | None = Field(default=None, gt=0)
    max_completion_tokens: int | None = Field(default=None, gt=0)
    stop: str | list[str] | None = None
    tools: list[dict[str, object]] | None = None
    tool_choice: str | dict[str, object] | None = None
    response_format: dict[str, object] | None = None
    reasoning_effort: Literal["minimal", "low", "medium", "high", "xhigh"] | None = None
    stream_options: StreamOptions | None = None
    metadata: dict[str, object] | None = None
    routing: RoutingRequestOptions | None = None
    user: str | None = None
