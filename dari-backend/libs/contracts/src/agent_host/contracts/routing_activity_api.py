"""Wire contracts for organization routing activity aggregates."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel


class RoutingActivitySummaryResponseBody(BaseModel):
    """Organization-wide provider usage for the selected activity filters."""

    messages_sent: int
    model_steps: int
    provider_input_tokens: int
    provider_cache_read_tokens: int
    provider_cache_write_tokens: int
    provider_output_tokens: int
    provider_total_tokens: int
    provider_spend_usd: str | None
    priced_model_steps: int
    unpriced_model_steps: int
    predicted_warm_requests: int
    predicted_warm_without_cache_read: int


class RoutingActivitySeriesPointResponseBody(BaseModel):
    """One model segment within one activity time bucket."""

    bucket_start: datetime
    model: str
    provider: str | None
    messages_sent: int
    model_steps: int
    provider_input_tokens: int
    provider_cache_read_tokens: int
    provider_cache_write_tokens: int
    provider_output_tokens: int
    provider_total_tokens: int
    provider_spend_usd: str | None
    priced_model_steps: int
    unpriced_model_steps: int


class RoutingActivityModelMixResponseBody(BaseModel):
    """Model-step volume for one selected downstream model."""

    model: str
    provider: str | None
    model_steps: int


class RoutingActivityApiKeyResponseBody(BaseModel):
    """Activity aggregated for one API key within the current filters."""

    api_key_id: str | None
    label: str
    key_prefix: str | None
    assigned_user_id: str | None
    assigned_user_name: str | None
    messages_sent: int
    model_steps: int
    provider_total_tokens: int
    provider_spend_usd: str | None
    priced_model_steps: int
    unpriced_model_steps: int
    latest_at: datetime


class RoutingActivityRouterOptionResponseBody(BaseModel):
    id: str
    name: str


class RoutingActivityApiKeyOptionResponseBody(BaseModel):
    id: str
    label: str
    key_prefix: str
    assigned_user_id: str | None
    assigned_user_name: str | None


class RoutingActivityUserOptionResponseBody(BaseModel):
    id: str
    name: str
    email: str


class RoutingActivityModelOptionResponseBody(BaseModel):
    id: str
    providers: list[str]


class RoutingActivityFilterOptionsResponseBody(BaseModel):
    routers: list[RoutingActivityRouterOptionResponseBody]
    api_keys: list[RoutingActivityApiKeyOptionResponseBody]
    users: list[RoutingActivityUserOptionResponseBody]
    models: list[RoutingActivityModelOptionResponseBody]
    providers: list[str]


class RoutingActivityOverviewResponseBody(BaseModel):
    """Overview aggregates for organization Chat Completions activity."""

    from_at: datetime
    to_at: datetime
    bucket_seconds: int
    summary: RoutingActivitySummaryResponseBody
    series: list[RoutingActivitySeriesPointResponseBody]
    model_mix: list[RoutingActivityModelMixResponseBody]
    api_keys: list[RoutingActivityApiKeyResponseBody]


class RoutingActivitySeriesResponseBody(BaseModel):
    """Shared time-series aggregates for Chat Completions activity."""

    from_at: datetime
    to_at: datetime
    bucket_seconds: int
    summary: RoutingActivitySummaryResponseBody
    series: list[RoutingActivitySeriesPointResponseBody]


class RoutingActivityModelsSummaryResponseBody(BaseModel):
    """Routing-switch totals for the selected activity filters."""

    model_steps: int
    observed_conversations: int
    switched_conversations: int
    model_switches: int
    cross_provider_switches: int


class RoutingActivityModelResponseBody(BaseModel):
    """Usage and execution outcomes for one selected model and provider."""

    model: str
    provider: str | None
    model_steps: int
    provider_input_tokens: int
    provider_cache_read_tokens: int
    provider_cache_write_tokens: int
    provider_output_tokens: int
    provider_total_tokens: int
    provider_spend_usd: str | None
    priced_model_steps: int
    unpriced_model_steps: int
    provider_latency_p95_ms: int | None
    non_completed_steps: int


class RoutingActivityModelTransitionResponseBody(BaseModel):
    """One adjacent model change within an observed conversation."""

    from_model: str
    from_provider: str
    to_model: str
    to_provider: str
    occurrences: int
    conversations: int
    tool_continuations: int


class RoutingActivityModelsResponseBody(BaseModel):
    """Model allocation and routing transitions for Chat Completions activity."""

    from_at: datetime
    to_at: datetime
    summary: RoutingActivityModelsSummaryResponseBody
    models: list[RoutingActivityModelResponseBody]
    transitions: list[RoutingActivityModelTransitionResponseBody]


class RoutingActivityIdentityApiKeyResponseBody(BaseModel):
    """Current metadata for an API key represented in an identity aggregate."""

    id: str
    label: str
    key_prefix: str
    status: Literal["active", "expired", "revoked"]
    model_steps: int


class RoutingActivityIdentityModelMixResponseBody(BaseModel):
    """Model-step volume for one model within one person or key aggregate."""

    model: str
    provider: str | None
    model_steps: int


class RoutingActivityIdentityResponseBody(BaseModel):
    """Activity attributed to one person or one unassigned API key."""

    id: str
    identity_type: Literal["person", "api_key"]
    user_id: str | None
    api_key_id: str | None
    name: str
    email: str | None
    api_keys: list[RoutingActivityIdentityApiKeyResponseBody]
    conversations: int
    messages_sent: int
    model_steps: int
    provider_total_tokens: int
    provider_cache_read_tokens: int
    provider_spend_usd: str | None
    latest_at: datetime
    model_mix: list[RoutingActivityIdentityModelMixResponseBody]


class RoutingActivityPersonSeriesPointResponseBody(BaseModel):
    """One person's aggregate within one activity time bucket."""

    bucket_start: datetime
    user_id: str
    messages_sent: int
    model_steps: int
    conversations: int
    provider_total_tokens: int
    provider_spend_usd: str | None


class RoutingActivityActivePeoplePointResponseBody(BaseModel):
    """Distinct people with routed activity in one time bucket."""

    bucket_start: datetime
    active_people: int


class RoutingActivityComparisonUserResponseBody(BaseModel):
    """One person included in the bounded comparison series."""

    id: str
    name: str
    email: str


class RoutingActivityPeopleKeysResponseBody(BaseModel):
    """Person and unassigned-key aggregates for Chat Completions activity."""

    from_at: datetime
    to_at: datetime
    identities: list[RoutingActivityIdentityResponseBody]
    identity_count: int
    limit: int
    offset: int
    next_offset: int | None


class RoutingActivityPeopleSeriesResponseBody(BaseModel):
    """People time-series aggregates for Chat Completions activity."""

    from_at: datetime
    to_at: datetime
    bucket_seconds: int
    active_people_series: list[RoutingActivityActivePeoplePointResponseBody]
    comparison_users: list[RoutingActivityComparisonUserResponseBody]
    people_series: list[RoutingActivityPersonSeriesPointResponseBody]
