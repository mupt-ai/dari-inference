"""Project routing request records into conversation view models."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.contracts import ReasoningEffort
from agent_host.contracts.routing_observability_api import RoutingAgentContext
from agent_host.db import ModelRouter, OrganizationApiKey, RoutingRequest, User

from ..routing_request_blobs import routing_request_blob_format

from .conversation_types import (
    PayloadKind,
    RoutingConversationRoute,
    RoutingConversationStep,
    RoutingConversationSkillEvent,
    RoutingConversationSummary,
)
from .query import activity_source_protocol
from .sql import thinking_level_value


@dataclass(frozen=True, slots=True)
class ConversationEntityMaps:
    routers: dict[str | None, ModelRouter]
    api_keys: dict[str | None, OrganizationApiKey]
    users: dict[str | None, User]


async def load_conversation_entity_maps(
    session: AsyncSession,
    records: Iterable[RoutingRequest],
) -> ConversationEntityMaps:
    materialized = tuple(records)
    router_ids = {record.router_id for record in materialized if record.router_id}
    api_key_ids = {record.api_key_id for record in materialized if record.api_key_id}
    user_ids = {
        record.attributed_user_id
        for record in materialized
        if record.attributed_user_id
    }
    routers = (
        {
            item.id: item
            for item in (
                await session.execute(
                    select(ModelRouter).where(ModelRouter.id.in_(router_ids))
                )
            ).scalars()
        }
        if router_ids
        else {}
    )
    api_keys = (
        {
            item.id: item
            for item in (
                await session.execute(
                    select(OrganizationApiKey).where(
                        OrganizationApiKey.id.in_(api_key_ids)
                    )
                )
            ).scalars()
        }
        if api_key_ids
        else {}
    )
    users = (
        {
            item.id: item
            for item in (
                await session.execute(select(User).where(User.id.in_(user_ids)))
            ).scalars()
        }
        if user_ids
        else {}
    )
    return ConversationEntityMaps(routers=routers, api_keys=api_keys, users=users)


def _latest_conversation_title(records: list[RoutingRequest]) -> str | None:
    """Pick the latest non-empty title so a regenerated title (e.g. the
    turn-10 re-run from the routing backend) overrides the first-turn title."""
    for record in reversed(records):
        if record.conversation_title:
            return record.conversation_title
    return None


def conversation_summary(
    records: list[RoutingRequest],
    *,
    entities: ConversationEntityMaps,
    title: str | None = None,
    model_switches: int | None = None,
) -> RoutingConversationSummary:
    first = records[0]
    last = records[-1]
    router = entities.routers.get(first.router_id)
    api_key = entities.api_keys.get(first.api_key_id)
    user = entities.users.get(first.attributed_user_id)
    current_router_zdr = bool(router and router.zdr)
    retention = _retention(records, current_router_zdr=current_router_zdr)
    source_protocol = activity_source_protocol(first.source_protocol)
    resolved_title = title if title is not None else _latest_conversation_title(records)
    model_path = consecutive_path(record.selected_model for record in records)
    provider_path = consecutive_path(record.selected_provider for record in records)
    spend_values = [
        Decimal(record.provider_total_cost_usd)
        for record in records
        if record.provider_total_cost_usd is not None
    ]
    priced_steps = sum(
        1
        for record in records
        if record.provider_pricing_known is True
        and record.selected_model is not None
        and record.selected_provider is not None
    )
    unpriced_steps = sum(
        1
        for record in records
        if record.provider_pricing_known is False
        and record.selected_model is not None
        and record.selected_provider is not None
    )
    return RoutingConversationSummary(
        conversation_ref=first.id,
        conversation_id=first.conversation_id or None,
        agent_session_id=first.agent_session_id or None,
        context_runs=len({record.conversation_id or record.id for record in records}),
        source_protocol=source_protocol,
        title=resolved_title,
        router_id=first.router_id,
        router_name=router.name if router is not None else None,
        api_key_id=first.api_key_id,
        api_key_label=api_key.label if api_key is not None else None,
        api_key_prefix=api_key.key_prefix if api_key is not None else None,
        attributed_user_id=first.attributed_user_id,
        attributed_user_name=(
            user.display_name or user.email if user is not None else None
        ),
        attributed_user_email=user.email if user is not None else None,
        first_at=first.received_at,
        last_at=last.received_at,
        messages_sent=sum(
            1 for record in records if record.request_kind == "user_message"
        ),
        model_steps=len(records),
        # The list passes the count stamped at ingest, matching its totals and
        # sort; the conversation page derives it from the complete ordered run.
        model_switches=(
            _context_run_switch_count(records)
            if model_switches is None
            else model_switches
        ),
        model_path=model_path,
        provider_path=provider_path,
        provider_total_tokens=sum(
            record.provider_total_tokens or 0 for record in records
        ),
        provider_spend_usd=(
            _decimal_text(sum(spend_values, start=Decimal("0")))
            if spend_values
            else None
        ),
        priced_model_steps=priced_steps,
        unpriced_model_steps=unpriced_steps,
        has_error=any(
            record.status in {"provider_error", "selector_error"} for record in records
        ),
        has_aborted=any(record.status == "aborted" for record in records),
        terminal_status=last.status,
        retention=retention,
    )


def request_agent_context(record: RoutingRequest) -> RoutingAgentContext:
    metadata = record.request_metadata
    context = metadata.get("agent_context") if isinstance(metadata, dict) else None
    return (
        RoutingAgentContext.model_validate(context)
        if isinstance(context, dict)
        else RoutingAgentContext(requestClass="unknown")
    )


def conversation_step(
    record: RoutingRequest,
    *,
    current_router_zdr: bool,
    skill_events: tuple[RoutingConversationSkillEvent, ...] = (),
) -> RoutingConversationStep:
    source_protocol = activity_source_protocol(record.source_protocol)
    selector_policy_bypassed = _selector_policy_bypassed(record)
    agent = request_agent_context(record)
    return RoutingConversationStep(
        id=record.id,
        conversation_id=record.conversation_id or None,
        source_protocol=source_protocol,
        request_kind=record.request_kind,
        status=record.status,
        error_code=record.error_code,
        error_message=record.error_message,
        selected_model=record.selected_model,
        selected_reasoning_effort=_selected_reasoning_effort(record),
        selected_provider=record.selected_provider,
        provider_input_tokens=record.provider_input_tokens,
        provider_cache_read_tokens=record.provider_cache_read_tokens,
        provider_cache_write_tokens=record.provider_cache_write_tokens,
        provider_output_tokens=record.provider_output_tokens,
        provider_total_tokens=record.provider_total_tokens,
        provider_spend_usd=_decimal_text(record.provider_total_cost_usd),
        provider_pricing_known=record.provider_pricing_known,
        selector_latency_ms=record.selector_latency_ms,
        provider_latency_ms=record.provider_latency_ms,
        total_latency_ms=record.total_latency_ms,
        message_count=record.message_count,
        has_declared_tools=record.has_tools,
        received_at=record.received_at,
        completed_at=record.completed_at,
        zdr=record.zdr or current_router_zdr,
        decision_source=(
            record.decision_details.get("decision_source")
            if isinstance(record.decision_details, dict)
            else None
        ),
        selector_reason=record.selector_reason,
        selector_policy_bypassed=selector_policy_bypassed,
        selector_selected_model=_selector_selected_model(record),
        selector_selected_reasoning_effort=_selector_selected_reasoning_effort(record),
        selector_lease_turns=_selector_lease_turns(record),
        client_request_available=payload_available(
            record,
            kind="client_request",
        ),
        client_response_available=payload_available(
            record,
            kind="client_response",
        ),
        selector_output_available=(
            not selector_policy_bypassed
            and payload_available(record, kind="selector_output")
        ),
        client_request_format=routing_request_blob_format(record),
        client_response_format=source_protocol,
        skill_events=skill_events,
        request_class=agent.requestClass,
        agent_id=agent.agentId,
        parent_agent_id=agent.parentAgentId,
        agent_type=agent.agentType,
    )


def _selector_policy_bypassed(record: RoutingRequest) -> bool:
    details = record.decision_details
    if (
        isinstance(details, dict)
        and details.get("selector_policy_bypass") == "single_candidate"
    ):
        return True
    # Older rows predate the explicit marker. The selector backends use this
    # exact reason only for their deterministic single-candidate fast path.
    return (
        record.selector_reason
        == "The router has only one compatible model/thinking-level pair."
    )


def _selected_reasoning_effort(record: RoutingRequest) -> ReasoningEffort | None:
    if not isinstance(record.decision_details, dict):
        return None
    return thinking_level_value(
        record.decision_details.get("selected_reasoning_effort")
    )


def _selector_selected_model(record: RoutingRequest) -> str | None:
    details = record.decision_details
    if not isinstance(details, dict):
        return None
    if details.get("decision_source") != "speculative_selector":
        return record.selected_model
    speculative = details.get("speculative_routing")
    if not isinstance(speculative, dict):
        return None
    value = speculative.get("next_model")
    return value if isinstance(value, str) else None


def _selector_selected_reasoning_effort(
    record: RoutingRequest,
) -> ReasoningEffort | None:
    details = record.decision_details
    if not isinstance(details, dict):
        return None
    if details.get("decision_source") != "speculative_selector":
        return _selected_reasoning_effort(record)
    speculative = details.get("speculative_routing")
    if not isinstance(speculative, dict):
        return None
    return thinking_level_value(speculative.get("next_reasoning_effort"))


def _selector_lease_turns(record: RoutingRequest) -> int | None:
    if not isinstance(record.decision_details, dict):
        return None
    value = record.decision_details.get("selector_lease_turns")
    return (
        value
        if isinstance(value, int) and not isinstance(value, bool) and value > 0
        else None
    )


def payload_available(
    record: RoutingRequest,
    *,
    kind: PayloadKind,
) -> bool:
    key = (
        record.request_blob_key
        if kind == "client_request"
        else record.response_blob_key
        if kind == "client_response"
        else record.selector_output_blob_key
    )
    return bool(record.blob_bucket and key)


def _retention(
    records: Iterable[RoutingRequest],
    *,
    current_router_zdr: bool,
) -> Literal["retained", "mixed", "zdr"]:
    materialized = tuple(records)
    if current_router_zdr or all(record.zdr for record in materialized):
        return "zdr"
    if any(record.zdr for record in materialized):
        return "mixed"
    return "retained"


def consecutive_path(values: Iterable[str | None]) -> tuple[str, ...]:
    path: list[str] = []
    for value in values:
        if value is not None and (not path or path[-1] != value):
            path.append(value)
    return tuple(path)


def consecutive_route_path(
    records: Iterable[RoutingRequest],
) -> tuple[RoutingConversationRoute, ...]:
    path: list[RoutingConversationRoute] = []
    for record in records:
        if record.selected_model is None:
            continue
        route = RoutingConversationRoute(
            model=record.selected_model,
            thinking_level=_selected_reasoning_effort(record),
        )
        if not path or path[-1] != route:
            path.append(route)
    return tuple(path)


def _context_run_switch_count(records: Iterable[RoutingRequest]) -> int:
    paths: dict[str, list[str]] = {}
    for record in records:
        path = paths.setdefault(record.conversation_id or record.id, [])
        if record.selected_model is not None and (
            not path or path[-1] != record.selected_model
        ):
            path.append(record.selected_model)
    return sum(max(0, len(path) - 1) for path in paths.values())


def _decimal_text(value: Decimal | str | int | float | None) -> str | None:
    if value is None:
        return None
    return format(Decimal(value), "f")
