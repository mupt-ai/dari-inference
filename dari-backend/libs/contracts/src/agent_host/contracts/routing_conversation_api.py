"""Wire contracts for inferred routed conversations."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from .reasoning_api import ReasoningEffort
from .routing_observability_api import AgentRequestClass
from .routing_api import (
    RoutingRequestBlobFormat,
    RoutingRequestStatus,
    RoutingSkillEvidenceSource,
    RoutingSourceProtocol,
)
from .routing_tool_exchange_api import RoutingToolExchangeResponseBody


class RoutingConversationSummaryResponseBody(BaseModel):
    """Metadata-only summary of one protocol-scoped routed conversation."""

    conversation_ref: str
    conversation_id: str | None
    agent_session_id: str | None
    context_runs: int
    source_protocol: RoutingSourceProtocol
    title: str | None
    router_id: str | None
    router_name: str | None
    api_key_id: str | None
    api_key_label: str | None
    api_key_prefix: str | None
    attributed_user_id: str | None
    attributed_user_name: str | None
    attributed_user_email: str | None
    first_at: datetime
    last_at: datetime
    messages_sent: int
    model_steps: int
    model_switches: int
    model_path: list[str]
    provider_path: list[str]
    provider_total_tokens: int
    provider_spend_usd: str | None
    priced_model_steps: int
    unpriced_model_steps: int
    has_error: bool
    has_aborted: bool
    terminal_status: RoutingRequestStatus
    retention: Literal["retained", "mixed", "zdr"]


class RoutingConversationsResponseBody(BaseModel):
    """One page of conversations for an attributed person or API key."""

    conversations: list[RoutingConversationSummaryResponseBody]
    conversation_count: int
    model_switches: int
    conversations_with_model_switches: int
    limit: int
    offset: int
    next_offset: int | None


class RoutingConversationRouteResponseBody(BaseModel):
    """One model/thinking-level pair in a consecutive route path."""

    model: str
    thinking_level: ReasoningEffort | None


class RoutingContextRunSummaryResponseBody(BaseModel):
    """One prefix-qualified routing lineage within an agent session."""

    context_run_ref: str
    conversation_id: str | None
    first_at: datetime
    last_at: datetime
    model_steps: int
    model_path: list[str]
    route_path: list[RoutingConversationRouteResponseBody]


class RoutingConversationSkillEventResponseBody(BaseModel):
    """One normalized skill observation attached to a routing step."""

    event_type: Literal["skill_use", "skill_load"]
    capability_id: str
    observed_name: str
    skill_version: str | None
    evidence_source: RoutingSkillEvidenceSource


class RoutingConversationStepResponseBody(BaseModel):
    """One persisted model step within a routed conversation."""

    id: str
    conversation_id: str | None
    source_protocol: RoutingSourceProtocol
    request_kind: str | None
    request_class: AgentRequestClass = "unknown"
    agent_id: str | None = None
    parent_agent_id: str | None = None
    agent_type: str | None = None
    status: RoutingRequestStatus
    error_code: str | None
    error_message: str | None
    selected_model: str | None
    selected_reasoning_effort: ReasoningEffort | None
    selected_provider: str | None
    provider_input_tokens: int | None
    provider_cache_read_tokens: int | None
    provider_cache_write_tokens: int | None
    provider_output_tokens: int | None
    provider_total_tokens: int | None
    provider_spend_usd: str | None
    provider_pricing_known: bool | None
    selector_latency_ms: int | None
    provider_latency_ms: int | None
    total_latency_ms: int | None
    # Canonical interaction-message count, not a native Responses item count.
    message_count: int
    has_declared_tools: bool
    received_at: datetime
    completed_at: datetime | None
    zdr: bool
    decision_source: str | None
    selector_reason: str | None
    selector_policy_bypassed: bool
    selector_selected_model: str | None
    selector_selected_reasoning_effort: ReasoningEffort | None
    selector_lease_turns: int | None
    client_request_url: str | None = None
    client_response_url: str | None = None
    selector_output_url: str | None = None
    client_request_format: RoutingRequestBlobFormat | None
    client_response_format: RoutingSourceProtocol
    skill_events: list[RoutingConversationSkillEventResponseBody] = Field(
        default_factory=list
    )


class RoutingConversationStreamResponseBody(BaseModel):
    request_class: AgentRequestClass
    agent_id: str | None
    parent_agent_id: str | None
    agent_type: str | None
    model_steps: int
    model_path: list[str]
    route_path: list[RoutingConversationRouteResponseBody]


class RoutingConversationResponseBody(BaseModel):
    """A conversation summary and one page of its ordered model steps.

    ``offset`` counts from the newest end of the conversation, so ``offset=0``
    returns the most recent page. ``steps`` stays chronological (oldest ->
    newest within the page). ``conversation`` always summarizes the complete
    conversation, not just the loaded page.
    """

    conversation: RoutingConversationSummaryResponseBody
    streams: list[RoutingConversationStreamResponseBody] = Field(default_factory=list)
    filtered_model_steps: int = 0
    focused_request_class: AgentRequestClass | None = None
    focused_agent_id: str | None = None
    context_runs: list[RoutingContextRunSummaryResponseBody]
    steps: list[RoutingConversationStepResponseBody]
    tool_exchanges: list[RoutingToolExchangeResponseBody] = Field(default_factory=list)
    tool_exchanges_truncated: bool = False
    limit: int
    offset: int
    has_more: bool
    next_offset: int | None
