from __future__ import annotations

from datetime import datetime

from agent_host.application import (
    SUPPORTED_ACTIVITY_SOURCE_PROTOCOLS,
    RoutingActivityModelsFilters,
    RoutingToolExchangePage,
    RoutingToolExchangeQuery,
)
from agent_host.db import (
    RoutingRequest,
    RoutingToolResultObservation,
    RoutingToolSkillEvent,
)

from routing_activity_test_support import ActivityEnv


def make_call(
    *,
    suffix: str,
    request_suffix: str,
    ordinal: int,
    call_id: str | None,
    exchange_hash: str | None,
    capability_id: str = "read_file",
) -> RoutingToolSkillEvent:
    return RoutingToolSkillEvent(
        id=f"rtse_{suffix}",
        routing_request_id=f"rr_{request_suffix}",
        event_type="tool_call",
        tool_call_id=call_id,
        exchange_context_hash=exchange_hash,
        capability_id=capability_id,
        observed_name=capability_id,
        evidence_source="model_tool_call",
        ordinal=ordinal,
    )


def make_result(
    *,
    suffix: str,
    request_suffix: str,
    ordinal: int,
    call_id: str,
    exchange_hash: str | None,
) -> RoutingToolResultObservation:
    return RoutingToolResultObservation(
        id=f"rtrso_{suffix}",
        routing_request_id=f"rr_{request_suffix}",
        tool_call_id=call_id,
        exchange_context_hash=exchange_hash,
        ordinal=ordinal,
    )


async def persist_exchange_rows(
    env: ActivityEnv,
    *,
    requests: list[RoutingRequest],
    calls: list[RoutingToolSkillEvent] | None = None,
    results: list[RoutingToolResultObservation] | None = None,
) -> None:
    env.session.add_all(requests)
    await env.session.flush()
    env.session.add_all([*(calls or ()), *(results or ())])
    await env.session.commit()


async def read_tool_exchanges(
    env: ActivityEnv,
    *,
    start: datetime,
    end: datetime,
    query: RoutingToolExchangeQuery = RoutingToolExchangeQuery(),
    source_protocols: tuple[str, ...] = SUPPORTED_ACTIVITY_SOURCE_PROTOCOLS,
    **filter_overrides: object,
) -> RoutingToolExchangePage:
    return await env.service.tool_exchanges(
        env.session,
        env.organization_id,
        user_id=env.user_id,
        filters=RoutingActivityModelsFilters(
            start=start,
            end=end,
            source_protocols=source_protocols,
            **filter_overrides,
        ),
        query=query,
    )
