"""Typed read model for emitted tool calls and observed results."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from agent_host.contracts import RoutingSourceProtocol

TOOL_EXCHANGE_DEFAULT_LIMIT = 50
TOOL_EXCHANGE_MAX_LIMIT = 200
TOOL_EXCHANGE_MAX_REQUEST_IDS = 100

ToolExchangeState = Literal["matched", "unmatched_call", "orphan_result"]
TOOL_EXCHANGE_STATES: tuple[ToolExchangeState, ...] = (
    "matched",
    "unmatched_call",
    "orphan_result",
)


@dataclass(frozen=True, slots=True)
class RoutingToolExchangeQuery:
    states: tuple[ToolExchangeState, ...] = TOOL_EXCHANGE_STATES
    capability_id: str | None = None
    request_ids: tuple[str, ...] = ()
    include_total: bool = True
    limit: int = TOOL_EXCHANGE_DEFAULT_LIMIT
    offset: int = 0


@dataclass(frozen=True, slots=True)
class RoutingMatchedToolExchange:
    state: Literal["matched"]
    tool_call_id: str
    capability_id: str
    observed_name: str
    source_protocol: RoutingSourceProtocol
    router_id: str
    api_key_id: str | None
    call_event_id: str
    call_request_id: str
    call_received_at: datetime
    call_completed_at: datetime
    result_observation_id: str
    result_request_id: str
    result_observed_at: datetime
    result_turnaround_ms: int


@dataclass(frozen=True, slots=True)
class RoutingUnmatchedToolCall:
    state: Literal["unmatched_call"]
    tool_call_id: str | None
    capability_id: str
    observed_name: str
    source_protocol: RoutingSourceProtocol
    router_id: str | None
    api_key_id: str | None
    call_event_id: str
    call_request_id: str
    call_received_at: datetime
    call_completed_at: datetime | None


@dataclass(frozen=True, slots=True)
class RoutingOrphanToolResult:
    state: Literal["orphan_result"]
    tool_call_id: str
    source_protocol: RoutingSourceProtocol
    router_id: str | None
    api_key_id: str | None
    result_observation_id: str
    result_request_id: str
    result_observed_at: datetime


RoutingToolExchange = (
    RoutingMatchedToolExchange | RoutingUnmatchedToolCall | RoutingOrphanToolResult
)


@dataclass(frozen=True, slots=True)
class RoutingToolExchangePage:
    total_items: int | None
    items: tuple[RoutingToolExchange, ...]
    next_offset: int | None
