"""Routing generation metadata schemas."""

from __future__ import annotations

from datetime import datetime
from pydantic import BaseModel


class RoutingProviderCallResponseBody(BaseModel):
    """One upstream provider call attached to a routing generation."""

    id: str
    purpose: str
    provider: str
    api: str
    model: str
    status: str
    upstream_generation_id: str | None = None
    upstream_request_id: str | None = None
    upstream_response_id: str | None = None
    error_code: str | None = None
    error_message: str | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None
    latency_ms: int | None = None
    created_at: datetime
    completed_at: datetime | None = None
    public_model: str | None = None


class RoutingSelectionResponseBody(BaseModel):
    """Routing selector decision attached to a routed generation."""

    virtual_model: str
    selector_model: str
    requested_candidates: list[str]
    effective_candidates: list[str]
    ranked_models: list[str]
    selected_model: str


class RoutingGenerationResponseBody(BaseModel):
    """One routing generation metadata row."""

    id: str
    request_id: str
    requested_model: str
    selected_model: str | None = None
    status: str
    stream: bool
    error_code: str | None = None
    error_message: str | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None
    created_at: datetime
    completed_at: datetime | None = None
    request_metadata: dict[str, object] | None = None
    routing: dict[str, object] | None = None
    routing_selection: RoutingSelectionResponseBody | None = None
    stream_options: dict[str, object] | None = None
    user: str | None = None
    provider_calls: list[RoutingProviderCallResponseBody]


class RoutingGenerationsResponseBody(BaseModel):
    """List response for routing generation metadata."""

    generations: list[RoutingGenerationResponseBody]
