"""Application models for organization routing conversations."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from agent_host.contracts import (
    ReasoningEffort,
    RoutingRequestBlobFormat,
    RoutingSkillEvidenceSource,
    RoutingSourceProtocol,
)

from agent_host.contracts.routing_observability_api import AgentRequestClass

from .tool_exchange_types import RoutingToolExchange

CONVERSATIONS_DEFAULT_LIMIT = 20
CONVERSATIONS_MAX_LIMIT = 100
CONVERSATION_DETAIL_DEFAULT_LIMIT = 25
CONVERSATION_DETAIL_MAX_LIMIT = 100

ConversationSortColumn = Literal[
    "last_active",
    "messages",
    "model_steps",
    "model_switches",
    "spend",
    "tokens",
]
SortDirection = Literal["asc", "desc"]
PayloadKind = Literal["client_request", "client_response", "selector_output"]


@dataclass(frozen=True, slots=True)
class RoutingConversationFilters:
    start: datetime
    end: datetime
    source_protocols: tuple[RoutingSourceProtocol, ...] = ("openai_chat",)
    router_id: str | None = None
    api_key_ids: tuple[str, ...] = ()
    user_ids: tuple[str, ...] = ()
    models: tuple[str, ...] = ()
    provider: str | None = None
    status: str | None = None
    key_source: str | None = None
    search: str = ""
    # Singular fields remain for existing internal callers.
    user_id: str | None = None
    api_key_id: str | None = None
    sort_by: ConversationSortColumn = "last_active"
    sort_direction: SortDirection = "desc"
    limit: int = CONVERSATIONS_DEFAULT_LIMIT
    offset: int = 0


@dataclass(frozen=True, slots=True)
class RoutingConversationSummary:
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
    model_path: tuple[str, ...]
    provider_path: tuple[str, ...]
    provider_total_tokens: int
    provider_spend_usd: str | None
    priced_model_steps: int
    unpriced_model_steps: int
    has_error: bool
    has_aborted: bool
    terminal_status: str
    retention: Literal["retained", "mixed", "zdr"]


@dataclass(frozen=True, slots=True)
class RoutingConversationPage:
    conversations: tuple[RoutingConversationSummary, ...]
    conversation_count: int
    model_switches: int
    conversations_with_model_switches: int
    limit: int
    offset: int
    next_offset: int | None


@dataclass(frozen=True, slots=True)
class RoutingConversationRoute:
    model: str
    thinking_level: ReasoningEffort | None


@dataclass(frozen=True, slots=True)
class RoutingContextRunSummary:
    context_run_ref: str
    conversation_id: str | None
    first_at: datetime
    last_at: datetime
    model_steps: int
    model_path: tuple[str, ...]
    route_path: tuple[RoutingConversationRoute, ...]


@dataclass(frozen=True, slots=True)
class RoutingConversationSkillEvent:
    event_type: Literal["skill_use", "skill_load"]
    capability_id: str
    observed_name: str
    skill_version: str | None
    evidence_source: RoutingSkillEvidenceSource


@dataclass(frozen=True, slots=True)
class RoutingConversationStep:
    id: str
    conversation_id: str | None
    source_protocol: RoutingSourceProtocol
    request_kind: str | None
    status: str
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
    client_request_available: bool
    client_response_available: bool
    selector_output_available: bool
    client_request_format: RoutingRequestBlobFormat | None
    client_response_format: RoutingSourceProtocol
    skill_events: tuple[RoutingConversationSkillEvent, ...] = ()
    request_class: AgentRequestClass = "unknown"
    agent_id: str | None = None
    parent_agent_id: str | None = None
    agent_type: str | None = None


@dataclass(frozen=True, slots=True)
class RoutingConversationStream:
    request_class: AgentRequestClass
    agent_id: str | None
    parent_agent_id: str | None
    agent_type: str | None
    model_steps: int
    model_path: tuple[str, ...]
    route_path: tuple[RoutingConversationRoute, ...]


@dataclass(frozen=True, slots=True)
class RoutingConversationDetail:
    conversation: RoutingConversationSummary
    context_runs: tuple[RoutingContextRunSummary, ...]
    steps: tuple[RoutingConversationStep, ...]
    limit: int
    offset: int
    has_more: bool
    next_offset: int | None
    tool_exchanges: tuple[RoutingToolExchange, ...] = ()
    tool_exchanges_truncated: bool = False
    streams: tuple[RoutingConversationStream, ...] = ()
    filtered_model_steps: int = 0
    focused_request_class: AgentRequestClass | None = None
    focused_agent_id: str | None = None


@dataclass(frozen=True, slots=True)
class RoutingConversationPayload:
    content_type: str
    chunks: AsyncIterator[bytes]
    request_format: RoutingRequestBlobFormat | None = None


@dataclass(frozen=True, slots=True)
class ConversationGroupKey:
    source_protocol: RoutingSourceProtocol
    conversation_key: str
    router_id: str | None
    api_key_id: str | None
    attributed_user_id: str | None
