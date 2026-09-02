"""Canonical read-time matching for emitted tool calls and observed results."""

from __future__ import annotations

from typing import Any, TypeVar, cast as type_cast

from sqlalchemy import (
    DateTime,
    Text,
    cast,
    func,
    literal,
    or_,
    select,
    true,
    union_all,
)
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased
from sqlalchemy.sql import Select
from sqlalchemy.sql.selectable import CTE, CompoundSelect

from agent_host.db import (
    RoutingRequest,
    RoutingToolResultObservation,
    RoutingToolSkillEvent,
)

from .query import (
    RoutingActivityModelsFilters,
    activity_source_protocol,
    dimension_criteria,
)
from .tool_exchange_types import (
    TOOL_EXCHANGE_MAX_LIMIT,
    TOOL_EXCHANGE_MAX_REQUEST_IDS,
    TOOL_EXCHANGE_STATES,
    RoutingToolExchange,
    RoutingToolExchangePage,
    RoutingToolExchangeQuery,
    RoutingMatchedToolExchange,
    RoutingOrphanToolResult,
    RoutingUnmatchedToolCall,
    ToolExchangeState,
)

_T = TypeVar("_T")


async def load_tool_exchanges(
    session: AsyncSession,
    *,
    organization_id: str,
    filters: RoutingActivityModelsFilters,
    query: RoutingToolExchangeQuery,
) -> RoutingToolExchangePage:
    normalized_query = validated_tool_exchange_query(query)
    exchange_rows = _tool_exchange_rows(
        organization_id=organization_id,
        filters=filters,
        query=normalized_query,
    ).cte("tool_exchange_rows")
    page = (
        select(exchange_rows)
        .order_by(*_exchange_order(exchange_rows))
        .offset(normalized_query.offset)
        .limit(normalized_query.limit + 1)
        .cte("tool_exchange_page")
    )
    if normalized_query.include_total:
        totals = (
            select(func.count().label("total_items"))
            .select_from(exchange_rows)
            .cte("tool_exchange_totals")
        )
        rows = (
            await session.execute(
                select(page, totals.c.total_items)
                .select_from(totals.outerjoin(page, true()))
                .order_by(*_exchange_order(page))
            )
        ).all()
        total_items: int | None = int(rows[0].total_items)
        page_rows = [row for row in rows if row.state is not None]
    else:
        page_rows = (
            await session.execute(select(page).order_by(*_exchange_order(page)))
        ).all()
        total_items = None
    has_more = len(page_rows) > normalized_query.limit
    return RoutingToolExchangePage(
        total_items=total_items,
        items=tuple(_tool_exchange(row) for row in page_rows[: normalized_query.limit]),
        next_offset=(
            normalized_query.offset + normalized_query.limit if has_more else None
        ),
    )


def validated_tool_exchange_query(
    query: RoutingToolExchangeQuery,
) -> RoutingToolExchangeQuery:
    states = tuple(dict.fromkeys(query.states))
    unsupported = set(states).difference(TOOL_EXCHANGE_STATES)
    if unsupported:
        names = ", ".join(sorted(unsupported))
        raise ValueError(f"Unsupported tool exchange state: {names}.")
    if not states:
        raise ValueError("Select at least one tool exchange state.")
    if not 1 <= query.limit <= TOOL_EXCHANGE_MAX_LIMIT:
        raise ValueError(
            f"Tool exchange page limit must be between 1 and {TOOL_EXCHANGE_MAX_LIMIT}."
        )
    if query.offset < 0:
        raise ValueError("Tool exchange page offset must be non-negative.")
    capability_id = query.capability_id.strip() if query.capability_id else None
    if capability_id is not None and len(capability_id) > 512:
        raise ValueError("Tool exchange capability IDs cannot exceed 512 characters.")
    if capability_id is not None and "orphan_result" in states:
        raise ValueError(
            "Capability-scoped tool exchanges cannot include orphan results."
        )
    request_ids = tuple(dict.fromkeys(query.request_ids))
    if len(request_ids) > TOOL_EXCHANGE_MAX_REQUEST_IDS:
        raise ValueError(
            f"Select at most {TOOL_EXCHANGE_MAX_REQUEST_IDS} routing request IDs."
        )
    if any(not request_id or len(request_id) > 128 for request_id in request_ids):
        raise ValueError("Routing request IDs must contain 1 to 128 characters.")
    return RoutingToolExchangeQuery(
        states=type_cast(tuple[ToolExchangeState, ...], states),
        capability_id=capability_id,
        request_ids=request_ids,
        include_total=query.include_total,
        limit=query.limit,
        offset=query.offset,
    )


def _tool_exchange_rows(
    *,
    organization_id: str,
    filters: RoutingActivityModelsFilters,
    query: RoutingToolExchangeQuery,
) -> Select[Any] | CompoundSelect[Any]:
    selected_results = _selected_result_matches(
        organization_id,
        filters,
        capability_id=query.capability_id,
        request_ids=query.request_ids,
    )
    branches: list[Select[Any]] = []
    if "matched" in query.states:
        branches.append(
            _matched_rows(
                selected_results,
                filters,
                capability_id=query.capability_id,
                request_ids=query.request_ids,
            )
        )
    if "unmatched_call" in query.states:
        branches.append(
            _unmatched_call_rows(
                selected_results,
                organization_id=organization_id,
                filters=filters,
                capability_id=query.capability_id,
                request_ids=query.request_ids,
            )
        )
    if "orphan_result" in query.states:
        branches.append(
            _orphan_result_rows(
                selected_results,
                organization_id=organization_id,
                filters=filters,
                request_ids=query.request_ids,
            )
        )
    return branches[0] if len(branches) == 1 else union_all(*branches)


def _selected_result_matches(
    organization_id: str,
    filters: RoutingActivityModelsFilters,
    *,
    capability_id: str | None,
    request_ids: tuple[str, ...],
) -> CTE:
    call_request = aliased(RoutingRequest, name="candidate_call_request")
    result_request = aliased(RoutingRequest, name="candidate_result_request")
    call_event = aliased(RoutingToolSkillEvent, name="candidate_call_event")
    selected_call_event_id = (
        select(call_event.id)
        .select_from(call_event)
        .join(call_request, call_request.id == call_event.routing_request_id)
        .where(
            call_event.event_type == "tool_call",
            *(
                (call_event.capability_id == capability_id,)
                if capability_id is not None
                else ()
            ),
            call_event.exchange_context_hash.is_not(None),
            call_event.tool_call_id.is_not(None),
            call_event.exchange_context_hash
            == RoutingToolResultObservation.exchange_context_hash,
            call_event.tool_call_id == RoutingToolResultObservation.tool_call_id,
            call_request.organization_id == result_request.organization_id,
            call_request.router_id == result_request.router_id,
            call_request.api_key_id.is_not_distinct_from(result_request.api_key_id),
            call_request.source_protocol == result_request.source_protocol,
            call_request.zdr.is_(False),
            call_request.completed_at.is_not(None),
            call_request.completed_at <= result_request.received_at,
        )
        .order_by(
            call_request.completed_at.desc(),
            call_request.id.desc(),
            call_event.id.desc(),
        )
        .limit(1)
        .correlate(RoutingToolResultObservation, result_request)
        .scalar_subquery()
    )
    relevant_results = (
        _request_scoped_result_ids(
            organization_id=organization_id,
            request_ids=request_ids,
        )
        if request_ids
        else None
    )
    selected = (
        select(
            RoutingToolResultObservation.id.label("result_observation_id"),
            selected_call_event_id.label("call_event_id"),
        )
        .select_from(RoutingToolResultObservation)
        .join(
            result_request,
            result_request.id == RoutingToolResultObservation.routing_request_id,
        )
    )
    if relevant_results is not None:
        selected = selected.join(
            relevant_results,
            relevant_results.c.result_observation_id
            == RoutingToolResultObservation.id,
        )
    return selected.where(
        *_result_window_criteria(
            result_request,
            organization_id,
            filters,
            request_ids=request_ids,
        )
    ).cte("selected_tool_result_matches")


def _matched_rows(
    selected_results: CTE,
    filters: RoutingActivityModelsFilters,
    *,
    capability_id: str | None,
    request_ids: tuple[str, ...],
) -> Select[Any]:
    call_request = aliased(RoutingRequest, name="matched_call_request")
    result_request = aliased(RoutingRequest, name="matched_result_request")
    return (
        select(
            literal("matched").label("state"),
            RoutingToolSkillEvent.tool_call_id.label("tool_call_id"),
            RoutingToolSkillEvent.capability_id.label("capability_id"),
            RoutingToolSkillEvent.observed_name.label("observed_name"),
            call_request.source_protocol.label("source_protocol"),
            call_request.router_id.label("router_id"),
            call_request.api_key_id.label("api_key_id"),
            RoutingToolSkillEvent.id.label("call_event_id"),
            call_request.id.label("call_request_id"),
            call_request.received_at.label("call_received_at"),
            call_request.completed_at.label("call_completed_at"),
            RoutingToolResultObservation.id.label("result_observation_id"),
            result_request.id.label("result_request_id"),
            result_request.received_at.label("result_observed_at"),
            result_request.received_at.label("activity_at"),
        )
        .select_from(selected_results)
        .join(
            RoutingToolResultObservation,
            RoutingToolResultObservation.id == selected_results.c.result_observation_id,
        )
        .join(
            result_request,
            result_request.id == RoutingToolResultObservation.routing_request_id,
        )
        .join(
            RoutingToolSkillEvent,
            RoutingToolSkillEvent.id == selected_results.c.call_event_id,
        )
        .join(call_request, call_request.id == RoutingToolSkillEvent.routing_request_id)
        .where(
            *dimension_criteria(filters, request=call_request),
            *(
                (RoutingToolSkillEvent.capability_id == capability_id,)
                if capability_id is not None
                else ()
            ),
            *(
                (
                    or_(
                        call_request.id.in_(request_ids),
                        result_request.id.in_(request_ids),
                    ),
                )
                if request_ids
                else ()
            ),
        )
    )


def _unmatched_call_rows(
    selected_results: CTE,
    *,
    organization_id: str,
    filters: RoutingActivityModelsFilters,
    capability_id: str | None,
    request_ids: tuple[str, ...],
) -> Select[Any]:
    call_request = aliased(RoutingRequest, name="unmatched_call_request")
    selected_call_exists = (
        select(literal(1))
        .select_from(selected_results)
        .where(selected_results.c.call_event_id == RoutingToolSkillEvent.id)
        .exists()
    )
    return (
        select(
            literal("unmatched_call").label("state"),
            RoutingToolSkillEvent.tool_call_id.label("tool_call_id"),
            RoutingToolSkillEvent.capability_id.label("capability_id"),
            RoutingToolSkillEvent.observed_name.label("observed_name"),
            call_request.source_protocol.label("source_protocol"),
            call_request.router_id.label("router_id"),
            call_request.api_key_id.label("api_key_id"),
            RoutingToolSkillEvent.id.label("call_event_id"),
            call_request.id.label("call_request_id"),
            call_request.received_at.label("call_received_at"),
            call_request.completed_at.label("call_completed_at"),
            _text_null().label("result_observation_id"),
            _text_null().label("result_request_id"),
            _datetime_null().label("result_observed_at"),
            call_request.received_at.label("activity_at"),
        )
        .select_from(RoutingToolSkillEvent)
        .join(call_request, call_request.id == RoutingToolSkillEvent.routing_request_id)
        .where(
            RoutingToolSkillEvent.event_type == "tool_call",
            call_request.organization_id == organization_id,
            *(
                (call_request.id.in_(request_ids),)
                if request_ids
                else (
                    call_request.received_at >= filters.start,
                    call_request.received_at < filters.end,
                )
            ),
            call_request.source_protocol.in_(filters.source_protocols),
            call_request.zdr.is_(False),
            *(
                (RoutingToolSkillEvent.capability_id == capability_id,)
                if capability_id is not None
                else ()
            ),
            ~selected_call_exists,
            *dimension_criteria(filters, request=call_request),
        )
    )


def _orphan_result_rows(
    selected_results: CTE,
    *,
    organization_id: str,
    filters: RoutingActivityModelsFilters,
    request_ids: tuple[str, ...],
) -> Select[Any]:
    result_request = aliased(RoutingRequest, name="orphan_result_request")
    selected_result_exists = (
        select(literal(1))
        .select_from(selected_results)
        .where(
            selected_results.c.result_observation_id == RoutingToolResultObservation.id,
            selected_results.c.call_event_id.is_not(None),
        )
        .exists()
    )
    return (
        select(
            literal("orphan_result").label("state"),
            RoutingToolResultObservation.tool_call_id.label("tool_call_id"),
            _text_null().label("capability_id"),
            _text_null().label("observed_name"),
            result_request.source_protocol.label("source_protocol"),
            result_request.router_id.label("router_id"),
            result_request.api_key_id.label("api_key_id"),
            _text_null().label("call_event_id"),
            _text_null().label("call_request_id"),
            _datetime_null().label("call_received_at"),
            _datetime_null().label("call_completed_at"),
            RoutingToolResultObservation.id.label("result_observation_id"),
            result_request.id.label("result_request_id"),
            result_request.received_at.label("result_observed_at"),
            result_request.received_at.label("activity_at"),
        )
        .select_from(RoutingToolResultObservation)
        .join(
            result_request,
            result_request.id == RoutingToolResultObservation.routing_request_id,
        )
        .where(
            *_result_window_criteria(
                result_request,
                organization_id,
                filters,
                request_ids=request_ids,
            ),
            *(
                (result_request.id.in_(request_ids),) if request_ids else ()
            ),
            ~selected_result_exists,
            *dimension_criteria(filters, request=result_request),
        )
    )


def _result_window_criteria(
    result_request: Any,
    organization_id: str,
    filters: RoutingActivityModelsFilters,
    *,
    request_ids: tuple[str, ...] = (),
) -> tuple[Any, ...]:
    return (
        result_request.organization_id == organization_id,
        *(
            ()
            if request_ids
            else (
                result_request.received_at >= filters.start,
                result_request.received_at < filters.end,
            )
        ),
        result_request.source_protocol.in_(filters.source_protocols),
        result_request.zdr.is_(False),
    )


def _request_scoped_result_ids(
    *,
    organization_id: str,
    request_ids: tuple[str, ...],
) -> CTE:
    requested_call_request = aliased(
        RoutingRequest,
        name="requested_call_request",
    )
    requested_call_event = aliased(
        RoutingToolSkillEvent,
        name="requested_call_event",
    )
    requested_call_pairs = (
        select(
            requested_call_event.exchange_context_hash.label(
                "exchange_context_hash"
            ),
            requested_call_event.tool_call_id.label("tool_call_id"),
        )
        .select_from(requested_call_event)
        .join(
            requested_call_request,
            requested_call_request.id == requested_call_event.routing_request_id,
        )
        .where(
            requested_call_request.id.in_(request_ids),
            requested_call_request.organization_id == organization_id,
            requested_call_event.event_type == "tool_call",
            requested_call_event.exchange_context_hash.is_not(None),
            requested_call_event.tool_call_id.is_not(None),
        )
        .distinct()
        .cte("requested_tool_call_pairs")
    )
    direct_result_request = aliased(RoutingRequest, name="direct_result_request")
    related_result_request = aliased(RoutingRequest, name="related_result_request")
    direct_results = (
        select(
            RoutingToolResultObservation.id.label("result_observation_id")
        )
        .select_from(RoutingToolResultObservation)
        .join(
            direct_result_request,
            direct_result_request.id
            == RoutingToolResultObservation.routing_request_id,
        )
        .where(
            direct_result_request.organization_id == organization_id,
            direct_result_request.id.in_(request_ids),
        )
    )
    related_results = (
        select(
            RoutingToolResultObservation.id.label("result_observation_id")
        )
        .select_from(requested_call_pairs)
        .join(
            RoutingToolResultObservation,
            (
                RoutingToolResultObservation.exchange_context_hash
                == requested_call_pairs.c.exchange_context_hash
            )
            & (
                RoutingToolResultObservation.tool_call_id
                == requested_call_pairs.c.tool_call_id
            ),
        )
        .join(
            related_result_request,
            related_result_request.id
            == RoutingToolResultObservation.routing_request_id,
        )
        .where(related_result_request.organization_id == organization_id)
    )
    return direct_results.union(related_results).cte(
        "request_scoped_tool_result_ids"
    )


def _exchange_order(rows: CTE) -> tuple[Any, ...]:
    return (
        rows.c.activity_at.desc(),
        rows.c.state,
        rows.c.tool_call_id.nulls_last(),
        rows.c.call_event_id.nulls_last(),
        rows.c.result_observation_id.nulls_last(),
    )


def _text_null() -> Any:
    return cast(literal(None), Text)


def _datetime_null() -> Any:
    return cast(literal(None), DateTime(timezone=True))


def _tool_exchange(row: Any) -> RoutingToolExchange:
    source_protocol = activity_source_protocol(row.source_protocol)
    if row.state == "matched":
        call_completed_at = _required(row.call_completed_at, "call_completed_at")
        result_observed_at = _required(
            row.result_observed_at,
            "result_observed_at",
        )
        return RoutingMatchedToolExchange(
            state="matched",
            tool_call_id=_required(row.tool_call_id, "tool_call_id"),
            capability_id=_required(row.capability_id, "capability_id"),
            observed_name=_required(row.observed_name, "observed_name"),
            source_protocol=source_protocol,
            router_id=_required(row.router_id, "router_id"),
            api_key_id=row.api_key_id,
            call_event_id=_required(row.call_event_id, "call_event_id"),
            call_request_id=_required(row.call_request_id, "call_request_id"),
            call_received_at=_required(row.call_received_at, "call_received_at"),
            call_completed_at=call_completed_at,
            result_observation_id=_required(
                row.result_observation_id,
                "result_observation_id",
            ),
            result_request_id=_required(row.result_request_id, "result_request_id"),
            result_observed_at=result_observed_at,
            result_turnaround_ms=max(
                0,
                int((result_observed_at - call_completed_at).total_seconds() * 1000),
            ),
        )
    if row.state == "unmatched_call":
        return RoutingUnmatchedToolCall(
            state="unmatched_call",
            tool_call_id=row.tool_call_id,
            capability_id=_required(row.capability_id, "capability_id"),
            observed_name=_required(row.observed_name, "observed_name"),
            source_protocol=source_protocol,
            router_id=row.router_id,
            api_key_id=row.api_key_id,
            call_event_id=_required(row.call_event_id, "call_event_id"),
            call_request_id=_required(row.call_request_id, "call_request_id"),
            call_received_at=_required(row.call_received_at, "call_received_at"),
            call_completed_at=row.call_completed_at,
        )
    if row.state == "orphan_result":
        return RoutingOrphanToolResult(
            state="orphan_result",
            tool_call_id=_required(row.tool_call_id, "tool_call_id"),
            source_protocol=source_protocol,
            router_id=row.router_id,
            api_key_id=row.api_key_id,
            result_observation_id=_required(
                row.result_observation_id,
                "result_observation_id",
            ),
            result_request_id=_required(row.result_request_id, "result_request_id"),
            result_observed_at=_required(
                row.result_observed_at,
                "result_observed_at",
            ),
        )
    raise ValueError(f"Unsupported tool exchange state: {row.state!r}.")


def _required(value: _T | None, field: str) -> _T:
    if value is None:
        raise ValueError(f"Tool exchange row is missing required field {field!r}.")
    return value
