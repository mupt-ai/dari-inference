"""Wire contracts for organization routing activity aggregates."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, computed_field

from .reasoning_api import ReasoningEffort
from .routing_api import ResolvedProviderKeySource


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
    savings_vs_most_expensive_usd: str | None = None


class RoutingActivitySeriesPointResponseBody(BaseModel):
    """One model/thinking-level segment within one activity time bucket."""

    bucket_start: datetime
    model: str
    thinking_level: ReasoningEffort | None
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
    """Model-step volume for one selected model and thinking level."""

    model: str
    thinking_level: ReasoningEffort | None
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


class RoutingActivityRouterSeriesPointResponseBody(BaseModel):
    """User messages for one router within one Activity time bucket."""

    bucket_start: datetime
    messages_sent: int


class RoutingActivityRouterSummaryResponseBody(BaseModel):
    """Compact request health for one router within the selected range."""

    router_id: str
    messages_sent: int
    completed_requests: int
    provider_error_requests: int
    selector_error_requests: int
    aborted_requests: int
    provider_spend_usd: str | None
    savings_vs_most_expensive_usd: str | None
    series: list[RoutingActivityRouterSeriesPointResponseBody]


class RoutingActivityRoutersResponseBody(BaseModel):
    """Per-router Activity summaries for compact organization surfaces."""

    from_at: datetime
    to_at: datetime
    bucket_seconds: int
    routers: list[RoutingActivityRouterSummaryResponseBody]


class RoutingActivityKeySourceResponseBody(BaseModel):
    """Usage for one way of paying for inference within the current filters.

    `subscription` steps were served by a personal Codex/Claude Code plan:
    their spend is what the traffic would have cost on the provider API, not
    an amount that was charged. Null covers steps recorded before key sources
    were reported, and steps that failed before a provider was chosen.
    """

    key_source: ResolvedProviderKeySource | None
    model_steps: int
    provider_input_tokens: int
    provider_cache_read_tokens: int
    provider_cache_write_tokens: int
    provider_output_tokens: int
    provider_total_tokens: int
    provider_spend_usd: str | None
    priced_model_steps: int
    unpriced_model_steps: int


class RoutingActivityOverviewResponseBody(BaseModel):
    """Overview aggregates for organization routing activity."""

    from_at: datetime
    to_at: datetime
    bucket_seconds: int
    summary: RoutingActivitySummaryResponseBody
    series: list[RoutingActivitySeriesPointResponseBody]
    model_mix: list[RoutingActivityModelMixResponseBody]
    api_keys: list[RoutingActivityApiKeyResponseBody]
    key_sources: list[RoutingActivityKeySourceResponseBody]


class RoutingActivitySeriesResponseBody(BaseModel):
    """Shared time-series aggregates for organization routing activity."""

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
    thinking_level_switches: int
    cross_provider_switches: int
    savings_vs_most_expensive_usd: str | None = None

    @computed_field
    @property
    def switched_conversation_rate(self) -> float:
        """Share of observed conversations with a model or thinking-level switch."""
        return _ratio(self.switched_conversations, self.observed_conversations)

    @computed_field
    @property
    def cross_provider_switch_rate(self) -> float:
        """Share of observed switches that changed providers."""
        return _ratio(self.cross_provider_switches, self.model_switches)


class RoutingActivityModelResponseBody(BaseModel):
    """Usage and outcomes for one selected model, thinking level, and provider."""

    model: str
    thinking_level: ReasoningEffort | None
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
    savings_vs_most_expensive_usd: str | None = None

    @computed_field
    @property
    def provider_cost_per_step_usd(self) -> str | None:
        """Known provider spend divided by model steps, or null when unpriced."""
        if self.provider_spend_usd is None or self.model_steps == 0:
            return None
        return format(Decimal(self.provider_spend_usd) / self.model_steps, "f")

    @computed_field
    @property
    def non_completion_rate(self) -> float:
        """Share of model steps whose persisted status was not completed."""
        return _ratio(self.non_completed_steps, self.model_steps)


class RoutingActivityModelTransitionResponseBody(BaseModel):
    """One adjacent model or thinking-level change within a conversation."""

    from_model: str
    from_thinking_level: ReasoningEffort | None
    from_provider: str
    to_model: str
    to_thinking_level: ReasoningEffort | None
    to_provider: str
    occurrences: int
    conversations: int
    tool_continuations: int
    switch_share: float


class RoutingActivityModelsResponseBody(BaseModel):
    """Model allocation and routing transitions for Chat Completions activity."""

    from_at: datetime
    to_at: datetime
    summary: RoutingActivityModelsSummaryResponseBody
    models: list[RoutingActivityModelResponseBody]
    transitions: list[RoutingActivityModelTransitionResponseBody]

    @computed_field
    @property
    def transitions_truncated(self) -> bool:
        """Whether exact transition rows omit switches included in the summary."""
        returned_occurrences = sum(item.occurrences for item in self.transitions)
        return returned_occurrences < (
            self.summary.model_switches + self.summary.thinking_level_switches
        )


def _ratio(numerator: int, denominator: int) -> float:
    if denominator == 0:
        return 0.0
    return numerator / denominator


class RoutingActivityIdentityApiKeyResponseBody(BaseModel):
    """Current metadata for an API key represented in an identity aggregate."""

    id: str
    label: str
    key_prefix: str
    status: Literal["active", "expired", "revoked"]
    model_steps: int


class RoutingActivityIdentityModelMixResponseBody(BaseModel):
    """Model-step volume for one model and thinking level in an identity."""

    model: str
    thinking_level: ReasoningEffort | None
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
