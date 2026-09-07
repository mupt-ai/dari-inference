"""Durable state transitions for the routing-billing Metronome outbox."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import cast

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.domain import BillingPolicyVersion, RoutingBillingTerminalOutcome

from .billing_models import RoutingBillingEvent
from .billing_repository_support import (
    BillingRecordConflictError,
    database_wall_clock_now,
    normalized_datetime,
    require_aware_datetime,
)

METRONOME_EVENT_DEDUPLICATION_WINDOW = timedelta(days=34)
METRONOME_INVOICE_FINALIZATION_GRACE = timedelta(hours=24)


@dataclass(frozen=True, slots=True)
class RoutingBillingDeliveryAttempt:
    """Frozen event payload after one attempt was durably recorded."""

    event_id: str
    organization_id: str
    request_id: str
    billing_policy_version: BillingPolicyVersion
    timestamp: datetime
    provider_cost_usd: Decimal
    billable_provider_cost_usd: Decimal
    benchmark_replay_cost_usd: Decimal
    raw_savings_usd: Decimal
    positive_savings_usd: Decimal
    router_fee_usd: Decimal
    customer_charge_usd: Decimal
    provider_key_source: str | None
    terminal_outcome: RoutingBillingTerminalOutcome
    deliverable: bool
    dead_letter_reason: str | None = None
    usage_estimated: bool = False


async def begin_routing_billing_delivery(
    session: AsyncSession,
    *,
    event_id: str,
    attempted_at: datetime | None = None,
) -> RoutingBillingDeliveryAttempt | None:
    """Record an attempt before I/O and freeze its already-calculated payload.

    A terminal local row returns ``None``. Events that crossed the safe replay
    window become an explicit dead letter without contacting Metronome.
    """

    event = await _lock_event(session, event_id=event_id)
    if event.delivery_status != "pending":
        return None
    now = await _normalized_now(session, supplied=attempted_at)
    finalized_at = normalized_datetime(event.finalized_at)
    event.delivery_attempt_count += 1
    event.last_delivery_attempt_at = now
    event.updated_at = now

    if now >= finalized_at + METRONOME_EVENT_DEDUPLICATION_WINDOW:
        reason = "dedup_window_expired"
        event.delivery_status = "dead_letter"
        event.last_delivery_error = reason
        return _attempt_from_event(
            event,
            deliverable=False,
            dead_letter_reason=reason,
        )

    timestamp = normalized_datetime(event.metronome_event_timestamp)
    if now >= _period_close_deadline(timestamp):
        event.metronome_event_timestamp = now
        event.billed_period_shifted = True
    event.last_delivery_error = None
    return _attempt_from_event(event, deliverable=True)


async def mark_routing_billing_event_ingested(
    session: AsyncSession,
    *,
    event_id: str,
    ingested_at: datetime | None = None,
) -> bool:
    """Mark a pending event accepted; a duplicate accepted retry is a no-op."""

    event = await _lock_event(session, event_id=event_id)
    if event.delivery_status == "ingested":
        return False
    if event.delivery_status != "pending":
        raise BillingRecordConflictError(
            "Only a pending routing billing event can become ingested."
        )
    now = await _normalized_now(session, supplied=ingested_at)
    event.delivery_status = "ingested"
    event.ingested_at = now
    event.last_delivery_error = None
    event.updated_at = now
    return True


async def record_routing_billing_delivery_failure(
    session: AsyncSession,
    *,
    event_id: str,
    reason: str,
    deterministic: bool,
    failed_at: datetime | None = None,
) -> bool:
    """Persist one sanitized failure without undoing a concurrent success."""

    normalized_reason = reason.strip()
    if not normalized_reason:
        raise ValueError("A delivery failure reason is required.")
    event = await _lock_event(session, event_id=event_id)
    if event.delivery_status == "ingested":
        return False
    if event.delivery_status == "dead_letter":
        return False
    if event.delivery_status != "pending":
        raise BillingRecordConflictError(
            "Only a pending routing billing event can record a delivery failure."
        )
    now = await _normalized_now(session, supplied=failed_at)
    event.last_delivery_error = normalized_reason
    if deterministic:
        event.delivery_status = "dead_letter"
    event.updated_at = now
    return True


async def record_routing_billing_delivery_task(
    session: AsyncSession,
    *,
    event_id: str,
    task_name: str,
    enqueued_at: datetime | None = None,
    expected_task_name: str | None = None,
) -> bool:
    """Persist a named task, compare-and-swapping the observed predecessor."""

    normalized_name = task_name.strip()
    if not normalized_name:
        raise ValueError("A delivery task name is required.")
    normalized_predecessor = (
        expected_task_name.strip() if expected_task_name is not None else None
    )
    if expected_task_name is not None and not normalized_predecessor:
        raise ValueError("A predecessor delivery task name is required.")
    event = await _lock_event(session, event_id=event_id)
    if event.delivery_status != "pending":
        return False
    if event.delivery_task_name == normalized_name:
        return False
    if normalized_predecessor is not None:
        # Reconciliation checks Cloud Tasks outside this row lock. Another
        # sweep may have already recorded a newer task in that interval;
        # never let the stale observer replace that newer task.
        if event.delivery_task_name != normalized_predecessor:
            return False
    elif event.delivery_task_name is not None:
        raise BillingRecordConflictError(
            "A different delivery task is already recorded for this event."
        )
    now = await _normalized_now(session, supplied=enqueued_at)
    event.delivery_task_name = normalized_name
    event.task_enqueued_at = now
    event.updated_at = now
    return True


async def list_routing_billing_events_without_tasks(
    session: AsyncSession,
    *,
    limit: int,
) -> tuple[str, ...]:
    """Return a bounded stable batch of pending outbox rows never enqueued."""

    _require_positive_limit(limit)
    rows = await session.scalars(
        select(RoutingBillingEvent.id)
        .where(
            RoutingBillingEvent.delivery_status == "pending",
            RoutingBillingEvent.delivery_task_name.is_(None),
        )
        .order_by(
            RoutingBillingEvent.updated_at,
            RoutingBillingEvent.finalized_at,
            RoutingBillingEvent.id,
        )
        .limit(limit)
    )
    return tuple(rows)


async def list_stale_routing_billing_tasks(
    session: AsyncSession,
    *,
    enqueued_before: datetime,
    limit: int,
) -> tuple[tuple[str, str], ...]:
    """Return pending named tasks old enough for an authoritative GetTask check."""

    _require_positive_limit(limit)
    require_aware_datetime(enqueued_before, field="enqueued_before")
    rows = (
        await session.execute(
            select(
                RoutingBillingEvent.id,
                RoutingBillingEvent.delivery_task_name,
            )
            .where(
                RoutingBillingEvent.delivery_status == "pending",
                RoutingBillingEvent.delivery_task_name.is_not(None),
                RoutingBillingEvent.task_enqueued_at
                <= normalized_datetime(enqueued_before),
            )
            .order_by(
                RoutingBillingEvent.updated_at,
                RoutingBillingEvent.task_enqueued_at,
                RoutingBillingEvent.id,
            )
            .limit(limit)
        )
    ).all()
    return tuple((event_id, task_name) for event_id, task_name in rows)


async def list_unalerted_stale_routing_billing_events(
    session: AsyncSession,
    *,
    finalized_before: datetime,
    limit: int,
) -> tuple[str, ...]:
    """Return pending events whose single grouped warning has not been emitted."""

    _require_positive_limit(limit)
    require_aware_datetime(finalized_before, field="finalized_before")
    rows = await session.scalars(
        select(RoutingBillingEvent.id)
        .where(
            RoutingBillingEvent.delivery_status == "pending",
            RoutingBillingEvent.stale_alerted_at.is_(None),
            RoutingBillingEvent.finalized_at <= normalized_datetime(finalized_before),
        )
        .order_by(RoutingBillingEvent.finalized_at, RoutingBillingEvent.id)
        .limit(limit)
    )
    return tuple(rows)


async def mark_routing_billing_event_stale_alerted(
    session: AsyncSession,
    *,
    event_id: str,
    alerted_at: datetime | None = None,
) -> bool:
    """Claim the one stale warning under the event lock."""

    event = await _lock_event(session, event_id=event_id)
    if event.delivery_status != "pending" or event.stale_alerted_at is not None:
        return False
    now = await _normalized_now(session, supplied=alerted_at)
    event.stale_alerted_at = now
    event.updated_at = now
    return True


async def _lock_event(
    session: AsyncSession,
    *,
    event_id: str,
) -> RoutingBillingEvent:
    event = await session.scalar(
        select(RoutingBillingEvent)
        .where(RoutingBillingEvent.id == event_id)
        .with_for_update()
    )
    if event is None:
        raise BillingRecordConflictError("Routing billing event does not exist.")
    return event


async def _normalized_now(
    session: AsyncSession,
    *,
    supplied: datetime | None,
) -> datetime:
    if supplied is None:
        return await database_wall_clock_now(session)
    require_aware_datetime(supplied, field="timestamp")
    return normalized_datetime(supplied)


def _attempt_from_event(
    event: RoutingBillingEvent,
    *,
    deliverable: bool,
    dead_letter_reason: str | None = None,
) -> RoutingBillingDeliveryAttempt:
    timestamp = event.metronome_event_timestamp
    if timestamp is None:
        raise BillingRecordConflictError(
            "A pending routing billing event has no Metronome timestamp."
        )
    return RoutingBillingDeliveryAttempt(
        event_id=event.id,
        organization_id=event.organization_id,
        request_id=event.request_id,
        billing_policy_version=cast(
            BillingPolicyVersion,
            event.billing_policy_version,
        ),
        timestamp=normalized_datetime(timestamp),
        provider_cost_usd=Decimal(event.provider_cost_usd),
        billable_provider_cost_usd=Decimal(event.billable_provider_cost_usd),
        benchmark_replay_cost_usd=Decimal(event.benchmark_replay_cost_usd),
        raw_savings_usd=Decimal(event.raw_savings_usd),
        positive_savings_usd=Decimal(event.positive_savings_usd),
        router_fee_usd=Decimal(event.router_fee_usd),
        customer_charge_usd=Decimal(event.customer_charge_usd),
        provider_key_source=event.provider_key_source,
        terminal_outcome=cast(
            RoutingBillingTerminalOutcome,
            event.terminal_outcome,
        ),
        usage_estimated=any(
            isinstance(attempt, dict) and attempt.get("usage_estimated") is True
            for attempt in event.provider_attempts
        ),
        deliverable=deliverable,
        dead_letter_reason=dead_letter_reason,
    )


def _period_close_deadline(timestamp: datetime) -> datetime:
    timestamp = normalized_datetime(timestamp).astimezone(UTC)
    if timestamp.month == 12:
        period_end = datetime(timestamp.year + 1, 1, 1, tzinfo=UTC)
    else:
        period_end = datetime(timestamp.year, timestamp.month + 1, 1, tzinfo=UTC)
    return period_end + METRONOME_INVOICE_FINALIZATION_GRACE


def _require_positive_limit(limit: int) -> None:
    if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
        raise ValueError("limit must be a positive integer.")
