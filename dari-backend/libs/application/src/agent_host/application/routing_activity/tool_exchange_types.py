"""Typed read model for emitted tool calls and observed results."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from agent_host.contracts import RoutingSourceProtocol

TOOL_EXCHANGE_DEFAULT_LIMIT = 50
TOOL_EXCHANGE_MAX_LIMIT = 200

ToolExchangeState = Literal["matched", "unmatched_call", "orphan_result"]
TOOL_EXCHANGE_STATES: tuple[ToolExchangeState, ...] = (
    "matched",
    "unmatched_call",
    "orphan_result",
)


@dataclass(frozen=True, slots=True)
class RoutingToolExchangeQuery:
    states: tuple[ToolExchangeState, ...] = TOOL_EXCHANGE_STATES
    limit: int = TOOL_EXCHANGE_DEFAULT_LIMIT
    offset: int = 0


@dataclass(frozen=True, slots=True)
class RoutingToolExchange:
    state: ToolExchangeState
    tool_call_id: str | None
    capability_id: str | None
    observed_name: str | None
    source_protocol: RoutingSourceProtocol
    router_id: str | None
    api_key_id: str | None
    call_event_id: str | None
    call_request_id: str | None
    call_received_at: datetime | None
    call_completed_at: datetime | None
    result_observation_id: str | None
    result_request_id: str | None
    result_observed_at: datetime | None
    observed_latency_ms: int | None


@dataclass(frozen=True, slots=True)
class RoutingToolExchangePage:
    total_items: int
    items: tuple[RoutingToolExchange, ...]
    next_offset: int | None
