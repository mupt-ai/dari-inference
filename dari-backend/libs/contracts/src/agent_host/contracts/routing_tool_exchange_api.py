"""Wire contracts for correlated routed tool exchanges."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel

from .routing_api import RoutingSourceProtocol

RoutingToolExchangeState = Literal["matched", "unmatched_call", "orphan_result"]


class RoutingToolExchangeResponseBody(BaseModel):
    """One emitted call, observed result, or exact pair of both."""

    state: RoutingToolExchangeState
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


class RoutingToolExchangesResponseBody(BaseModel):
    """One bounded page of canonical routed tool exchanges."""

    total_items: int
    items: list[RoutingToolExchangeResponseBody]
    next_offset: int | None
