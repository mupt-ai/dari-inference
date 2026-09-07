"""State-machine tests for the canonical-event Metronome outbox."""

from __future__ import annotations

from datetime import timedelta

import pytest

from agent_host.db import (
    BillingRecordConflictError,
    RoutingBillingEvent,
    begin_routing_billing_delivery,
    mark_routing_billing_event_ingested,
    record_routing_billing_delivery_failure,
)

from billing_repository_test_support import (
    NOW,
    SessionFactory,
    as_utc,
    billing_event,
    seed_organization,
    sqlite_sessions as sqlite_sessions,
)


async def _persist_event(
    sessions: SessionFactory,
    *,
    suffix: str,
) -> tuple[str, str]:
    async with sessions() as session:
        organization_id = await seed_organization(session, suffix)
        event_id = f"rbill_{suffix}"
        session.add(
            billing_event(
                event_id=event_id,
                organization_id=organization_id,
                request_id=f"request_{suffix}",
            )
        )
        await session.commit()
        return organization_id, event_id


@pytest.mark.asyncio
async def test_delivery_stops_at_deduplication_boundary(
    sqlite_sessions: SessionFactory,
) -> None:
    _, event_id = await _persist_event(sqlite_sessions, suffix="dedup_expired")
    async with sqlite_sessions() as session:
        event = await session.get(RoutingBillingEvent, event_id)
        assert event is not None
        attempted_at = as_utc(event.finalized_at) + timedelta(days=34)
        attempt = await begin_routing_billing_delivery(
            session,
            event_id=event_id,
            attempted_at=attempted_at,
        )
        assert attempt is not None
        assert attempt.deliverable is False
        assert attempt.dead_letter_reason == "dedup_window_expired"
        await session.commit()

    async with sqlite_sessions() as session:
        event = await session.get(RoutingBillingEvent, event_id)
        assert event is not None
        assert event.delivery_status == "dead_letter"
        assert event.delivery_attempt_count == 1
        assert await begin_routing_billing_delivery(session, event_id=event_id) is None


@pytest.mark.asyncio
async def test_transient_failure_then_acceptance_preserves_one_terminal_state(
    sqlite_sessions: SessionFactory,
) -> None:
    _, event_id = await _persist_event(sqlite_sessions, suffix="retry_then_success")
    async with sqlite_sessions() as session:
        attempt = await begin_routing_billing_delivery(
            session,
            event_id=event_id,
            attempted_at=NOW + timedelta(minutes=1),
        )
        assert attempt is not None and attempt.deliverable
        await session.commit()
        assert await record_routing_billing_delivery_failure(
            session,
            event_id=event_id,
            reason="metronome_transient",
            deterministic=False,
            failed_at=NOW + timedelta(minutes=2),
        )
        await session.commit()
        assert await mark_routing_billing_event_ingested(
            session,
            event_id=event_id,
            ingested_at=NOW + timedelta(minutes=3),
        )
        await session.commit()
        assert not await mark_routing_billing_event_ingested(
            session,
            event_id=event_id,
            ingested_at=NOW + timedelta(minutes=4),
        )
        assert not await record_routing_billing_delivery_failure(
            session,
            event_id=event_id,
            reason="late_timeout",
            deterministic=False,
        )

        event = await session.get(RoutingBillingEvent, event_id)
        assert event is not None
        assert event.delivery_status == "ingested"
        assert event.last_delivery_error is None


@pytest.mark.asyncio
async def test_deterministic_failure_dead_letters_and_cannot_be_accepted(
    sqlite_sessions: SessionFactory,
) -> None:
    _, event_id = await _persist_event(sqlite_sessions, suffix="invalid_event")
    async with sqlite_sessions() as session:
        assert await record_routing_billing_delivery_failure(
            session,
            event_id=event_id,
            reason="metronome_request_invalid",
            deterministic=True,
            failed_at=NOW + timedelta(minutes=1),
        )
        await session.commit()
        with pytest.raises(BillingRecordConflictError):
            await mark_routing_billing_event_ingested(session, event_id=event_id)
