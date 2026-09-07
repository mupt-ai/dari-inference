"""Canonical routing billing events and the sweep's repair queries."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import cast

from sqlalchemy import delete, exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.domain import (
    BillingPolicyVersion,
    RoutingBillingTerminalOutcome,
    billing_policy_updates_projection,
)

from .billing_models import RoutingBillingEvent, RoutingRequestLease
from .billing_repository_support import (
    BillingRecordConflictError,
    BillingRepositoryError,
    IdempotentRecordResult,
    assert_fields_match,
    database_now,
    database_wall_clock_now,
    insert_do_nothing,
    normalized_datetime,
    require_aware_datetime,
    require_transient,
)
from .billing_state_repository import lock_organization_billing_state
from .models import RoutingRequest


@dataclass(frozen=True, slots=True)
class BillingEventFinalizationResult:
    event: RoutingBillingEvent
    created: bool
    projection_charge_applied: bool
    lease_released: bool


_IMMUTABLE_FIELDS = (
    "organization_id",
    "request_id",
    "billing_policy_version",
    "event_schema_version",
    "provider_attempts",
    "provider",
    "model",
    "provider_key_source",
    "provider_request_id",
    "provider_input_tokens",
    "provider_cache_read_tokens",
    "provider_cache_write_tokens",
    "provider_output_tokens",
    "provider_input_cost_usd",
    "provider_cache_read_cost_usd",
    "provider_cache_write_cost_usd",
    "provider_output_cost_usd",
    "provider_cost_usd",
    "provider_pricing_known",
    "billable_provider_cost_usd",
    "benchmark_replay_cost_usd",
    "benchmark_pricing_known",
    "raw_savings_usd",
    "positive_savings_usd",
    "router_fee_usd",
    "customer_charge_usd",
    "terminal_outcome",
    "admitted_at",
    "finalized_at",
)


async def finalize_routing_billing_event(
    session: AsyncSession,
    proposed: RoutingBillingEvent,
) -> BillingEventFinalizationResult:
    """Insert one canonical event, decrement once, and release its lease once."""
    require_transient(proposed)
    require_aware_datetime(proposed.admitted_at, field="admitted_at")
    require_aware_datetime(proposed.finalized_at, field="finalized_at")
    if proposed.metronome_event_timestamp is not None:
        require_aware_datetime(
            proposed.metronome_event_timestamp,
            field="metronome_event_timestamp",
        )
    if proposed.delivery_status not in {"pending", "not_billable"}:
        raise BillingRepositoryError(
            "A canonical event must start pending or not_billable."
        )
    if any(
        value is not None
        for value in (
            proposed.delivery_task_name,
            proposed.task_enqueued_at,
            proposed.last_delivery_attempt_at,
            proposed.ingested_at,
            proposed.last_delivery_error,
            proposed.stale_alerted_at,
        )
    ) or proposed.delivery_attempt_count not in {None, 0}:
        raise BillingRepositoryError(
            "A canonical event must start without delivery side effects."
        )
    if proposed.billed_period_shifted not in {None, False}:
        raise BillingRepositoryError(
            "A canonical event cannot start with a shifted billing period."
        )

    state = await lock_organization_billing_state(
        session,
        organization_id=proposed.organization_id,
    )
    event_result = await _insert_routing_billing_event_once(session, proposed)
    projection_charge_applied = False
    now = await database_wall_clock_now(session)
    if event_result.created and billing_policy_updates_projection(
        cast(BillingPolicyVersion, proposed.billing_policy_version)
    ):
        current_balance = Decimal(state.projected_spendable_balance_usd)
        charge = Decimal(event_result.record.customer_charge_usd)
        state.projected_spendable_balance_usd = max(
            current_balance - charge,
            Decimal("0"),
        )
        projection_charge_applied = charge > 0
        if projection_charge_applied:
            state.updated_at = now

    lease_result = await session.execute(
        delete(RoutingRequestLease).where(
            RoutingRequestLease.request_id == proposed.request_id,
            RoutingRequestLease.organization_id == proposed.organization_id,
        )
    )
    return BillingEventFinalizationResult(
        event=event_result.record,
        created=event_result.created,
        projection_charge_applied=projection_charge_applied,
        lease_released=bool(lease_result.rowcount),
    )


async def attach_routing_billing_event_to_request(
    session: AsyncSession,
    *,
    organization_id: str,
    request_id: str,
    routing_request_id: str,
) -> bool:
    """Attach a later full routing report without creating accounting state."""
    event = await session.scalar(
        select(RoutingBillingEvent)
        .where(RoutingBillingEvent.request_id == request_id)
        .with_for_update()
    )
    if event is None:
        return False
    await _validate_routing_request_link(
        session,
        organization_id=organization_id,
        request_id=request_id,
        routing_request_id=routing_request_id,
        billing_policy_version=cast(BillingPolicyVersion, event.billing_policy_version),
        billing_terminal_outcome=cast(
            RoutingBillingTerminalOutcome,
            event.terminal_outcome,
        ),
        billing_provider_attempts=event.provider_attempts,
        admitted_at=event.admitted_at,
        finalized_at=event.finalized_at,
    )
    if event.organization_id != organization_id:
        raise BillingRecordConflictError(
            "Canonical billing event belongs to a different organization."
        )
    if event.routing_request_id is None:
        event.routing_request_id = routing_request_id
        event.updated_at = await database_now(session)
        return True
    if event.routing_request_id != routing_request_id:
        raise BillingRecordConflictError(
            "Canonical billing event is already linked to another routing row."
        )
    return False


async def find_routing_request_id_for_billing_event(
    session: AsyncSession,
    *,
    organization_id: str,
    request_id: str,
    billing_policy_version: BillingPolicyVersion,
    billing_terminal_outcome: RoutingBillingTerminalOutcome,
    billing_provider_attempts: list[dict[str, object]],
    admitted_at: datetime,
    finalized_at: datetime,
) -> str | None:
    """Return and validate an already-persisted full report, when present."""
    routing_request_id = await session.scalar(
        select(RoutingRequest.id).where(RoutingRequest.request_id == request_id)
    )
    if routing_request_id is None:
        return None
    await _validate_routing_request_link(
        session,
        organization_id=organization_id,
        request_id=request_id,
        routing_request_id=routing_request_id,
        billing_policy_version=billing_policy_version,
        billing_terminal_outcome=billing_terminal_outcome,
        billing_provider_attempts=billing_provider_attempts,
        admitted_at=admitted_at,
        finalized_at=finalized_at,
    )
    return routing_request_id


async def _insert_routing_billing_event_once(
    session: AsyncSession,
    proposed: RoutingBillingEvent,
) -> IdempotentRecordResult[RoutingBillingEvent]:
    if proposed.routing_request_id is not None:
        await _validate_routing_request_link(
            session,
            organization_id=proposed.organization_id,
            request_id=proposed.request_id,
            routing_request_id=proposed.routing_request_id,
            billing_policy_version=cast(
                BillingPolicyVersion,
                proposed.billing_policy_version,
            ),
            billing_terminal_outcome=cast(
                RoutingBillingTerminalOutcome,
                proposed.terminal_outcome,
            ),
            billing_provider_attempts=proposed.provider_attempts,
            admitted_at=proposed.admitted_at,
            finalized_at=proposed.finalized_at,
        )

    created = await insert_do_nothing(session, proposed)
    winner = await session.scalar(
        select(RoutingBillingEvent)
        .where(RoutingBillingEvent.request_id == proposed.request_id)
        .with_for_update()
    )
    if winner is None:
        raise BillingRecordConflictError(
            "Canonical billing event conflicted on a non-request identity."
        )
    assert_fields_match(
        winner,
        proposed,
        fields=_IMMUTABLE_FIELDS,
        record_name="canonical billing event",
    )
    if proposed.routing_request_id is not None:
        if winner.routing_request_id is None:
            winner.routing_request_id = proposed.routing_request_id
            winner.updated_at = await database_now(session)
        elif winner.routing_request_id != proposed.routing_request_id:
            raise BillingRecordConflictError(
                "Canonical billing event is already linked to another routing row."
            )
    return IdempotentRecordResult(record=winner, created=created)


async def _validate_routing_request_link(
    session: AsyncSession,
    *,
    organization_id: str,
    request_id: str,
    routing_request_id: str,
    billing_policy_version: BillingPolicyVersion,
    billing_terminal_outcome: RoutingBillingTerminalOutcome,
    billing_provider_attempts: list[dict[str, object]],
    admitted_at: datetime,
    finalized_at: datetime,
) -> None:
    routing_request = await session.get(RoutingRequest, routing_request_id)
    if routing_request is None:
        raise BillingRecordConflictError(
            "Canonical event links an unknown routing row."
        )
    if (
        routing_request.request_id != request_id
        or routing_request.organization_id != organization_id
    ):
        raise BillingRecordConflictError(
            "Canonical event and routing row have different request ownership."
        )
    if (
        routing_request.billing_policy_version != billing_policy_version
        or routing_request.admitted_at is None
        or normalized_datetime(routing_request.admitted_at)
        != normalized_datetime(admitted_at)
    ):
        raise BillingRecordConflictError(
            "Canonical event and routing row have different billing admission stamps."
        )
    if routing_request.completed_at is None or normalized_datetime(
        routing_request.completed_at
    ) != normalized_datetime(finalized_at):
        raise BillingRecordConflictError(
            "Canonical event and routing row have different finalization timestamps."
        )
    if (
        routing_request.billing_terminal_outcome != billing_terminal_outcome
        or routing_request.billing_provider_attempts != billing_provider_attempts
    ):
        raise BillingRecordConflictError(
            "Canonical event and routing row have different provider billing facts."
        )


async def list_finalized_routing_requests_without_billing_events(
    session: AsyncSession,
    *,
    completed_before: datetime,
    limit: int,
) -> tuple[RoutingRequest, ...]:
    """Return finalized savings requests whose exact facts can rebuild an event."""
    if limit < 1:
        raise ValueError("Reconciliation query limit must be positive.")
    require_aware_datetime(completed_before, field="completed_before")
    existing_event = exists(
        select(RoutingBillingEvent.id).where(
            RoutingBillingEvent.request_id == RoutingRequest.request_id
        )
    )
    rows = await session.scalars(
        select(RoutingRequest)
        .where(
            RoutingRequest.billing_policy_version == "savings_v1",
            RoutingRequest.organization_id.is_not(None),
            RoutingRequest.completed_at.is_not(None),
            RoutingRequest.completed_at <= normalized_datetime(completed_before),
            ~existing_event,
        )
        .order_by(
            func.coalesce(
                RoutingRequest.billing_reconciliation_attempted_at,
                RoutingRequest.completed_at,
            ),
            RoutingRequest.completed_at,
            RoutingRequest.request_id,
        )
        .limit(limit)
    )
    return tuple(rows)
