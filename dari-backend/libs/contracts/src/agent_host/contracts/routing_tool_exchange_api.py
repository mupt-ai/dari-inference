"""Wire contracts for correlated routed tool exchanges."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from .routing_api import RoutingSourceProtocol

RoutingToolExchangeState = Literal["matched", "unmatched_call", "orphan_result"]


class _RoutingToolExchangeResponseBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_protocol: RoutingSourceProtocol
    router_id: str | None
    api_key_id: str | None


class RoutingMatchedToolExchangeResponseBody(_RoutingToolExchangeResponseBody):
    """An exact emitted-call and observed-result pair."""

    state: Literal["matched"]
    tool_call_id: str
    capability_id: str
    observed_name: str
    router_id: str
    call_event_id: str
    call_request_id: str
    call_received_at: datetime
    call_completed_at: datetime
    result_observation_id: str
    result_request_id: str
    result_observed_at: datetime
    result_turnaround_ms: int


class RoutingUnmatchedToolCallResponseBody(_RoutingToolExchangeResponseBody):
    """An emitted tool call with no observed result."""

    state: Literal["unmatched_call"]
    tool_call_id: str | None
    capability_id: str
    observed_name: str
    call_event_id: str
    call_request_id: str
    call_received_at: datetime
    call_completed_at: datetime | None


class RoutingOrphanToolResultResponseBody(_RoutingToolExchangeResponseBody):
    """An observed result that cannot be matched to an emitted call."""

    state: Literal["orphan_result"]
    tool_call_id: str
    result_observation_id: str
    result_request_id: str
    result_observed_at: datetime


RoutingToolExchangeResponseBody = Annotated[
    RoutingMatchedToolExchangeResponseBody
    | RoutingUnmatchedToolCallResponseBody
    | RoutingOrphanToolResultResponseBody,
    Field(discriminator="state"),
]


class RoutingToolExchangesResponseBody(BaseModel):
    """One bounded page of canonical routed tool exchanges."""

    total_items: int | None
    items: list[RoutingToolExchangeResponseBody]
    next_offset: int | None
