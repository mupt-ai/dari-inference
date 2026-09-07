from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy.exc import IntegrityError

from agent_host.db import (
    BillingRecordConflictError,
    OrganizationBillingState,
    RoutingRequest,
    acquire_routing_request_lease,
    attach_routing_billing_event_to_request,
    finalize_routing_billing_event,
)

from billing_repository_test_support import (
    NOW,
    SessionFactory,
    billing_event,
    seed_organization,
    sqlite_sessions as sqlite_sessions,
)


@pytest.mark.parametrize(
    ("case", "changes", "constraint_name"),
    [
        ("empty_event_id", {"id": ""}, "ck_routing_billing_events_id_valid"),
        (
            "oversized_event_id",
            {"id": "x" * 129},
            "ck_routing_billing_events_id_valid",
        ),
        (
            "empty_request_id",
            {"request_id": ""},
            "ck_routing_billing_events_request_id_non_empty",
        ),
        (
            "negative_input_tokens",
            {"provider_input_tokens": -1},
            "ck_routing_billing_events_tokens_nonnegative",
        ),
        (
            "negative_cache_read_tokens",
            {"provider_cache_read_tokens": -1},
            "ck_routing_billing_events_tokens_nonnegative",
        ),
        (
            "negative_cache_write_tokens",
            {"provider_cache_write_tokens": -1},
            "ck_routing_billing_events_tokens_nonnegative",
        ),
        (
            "negative_output_tokens",
            {"provider_output_tokens": -1},
            "ck_routing_billing_events_tokens_nonnegative",
        ),
        (
            "provider_cost_component_mismatch",
            {"provider_cost_usd": Decimal("1.1")},
            "ck_routing_billing_events_provider_cost_components",
        ),
        (
            "positive_savings_not_clamped",
            {"positive_savings_usd": Decimal("1")},
            "ck_routing_billing_events_positive_savings_clamped",
        ),
        (
            "active_zero_charge_still_deliverable",
            {
                "billable_provider_cost_usd": Decimal("0"),
                "router_fee_usd": Decimal("0"),
                "customer_charge_usd": Decimal("0"),
            },
            "ck_routing_billing_events_active_delivery_charge_coherent",
        ),
        (
            "not_billable_has_charge",
            {
                "delivery_status": "not_billable",
                "metronome_event_timestamp": None,
            },
            "ck_routing_billing_events_not_billable_zero_charge",
        ),
        (
            "finalized_before_admission",
            {"finalized_at": NOW - timedelta(seconds=1)},
            "ck_routing_billing_events_time_ordered",
        ),
        (
            "deliverable_missing_event_time",
            {"metronome_event_timestamp": None},
            "ck_routing_billing_events_delivery_timestamp_coherent",
        ),
        (
            "task_missing_enqueue_time",
            {"delivery_task_name": "tasks/deliver"},
            "ck_routing_billing_events_task_enqueue_coherent",
        ),
        (
            "enqueue_time_missing_task",
            {"task_enqueued_at": NOW},
            "ck_routing_billing_events_task_enqueue_coherent",
        ),
        (
            "attempt_missing_attempt_time",
            {"delivery_attempt_count": 1},
            "ck_routing_billing_events_attempt_time_coherent",
        ),
        (
            "attempt_time_without_attempt",
            {
                "delivery_attempt_count": 0,
                "last_delivery_attempt_at": NOW,
            },
            "ck_routing_billing_events_attempt_time_coherent",
        ),
        (
            "pending_event_has_ingested_time",
            {"ingested_at": NOW},
            "ck_routing_billing_events_ingested_time_coherent",
        ),
    ],
)
@pytest.mark.asyncio
async def test_routing_billing_event_database_checks_reject_invalid_facts(
    sqlite_sessions: SessionFactory,
    case: str,
    changes: dict[str, object],
    constraint_name: str,
) -> None:
    async with sqlite_sessions() as session:
        organization_id = await seed_organization(session, f"event_check_{case}")
        proposed = billing_event(
            event_id=f"event-{case}",
            organization_id=organization_id,
            request_id=f"request-{case}",
        )
        for field, value in changes.items():
            setattr(proposed, field, value)
        session.add(proposed)

        with pytest.raises(IntegrityError) as exc_info:
            await session.flush()

        assert constraint_name in str(exc_info.value.orig)


@pytest.mark.asyncio
async def test_canonical_finalization_decrements_and_releases_exactly_once(
    sqlite_sessions: SessionFactory,
) -> None:
    async with sqlite_sessions() as session:
        organization_id = await seed_organization(
            session,
            "event_once",
            admission_ready=True,
        )
        lease = await acquire_routing_request_lease(
            session,
            organization_id=organization_id,
            request_id="request-once",
            lease_duration=timedelta(minutes=31),
        )
        assert lease.outcome == "acquired"

        event = billing_event(
            event_id="bill_event_once",
            organization_id=organization_id,
            request_id="request-once",
        )
        finalized = await finalize_routing_billing_event(session, event)
        assert finalized.created is True
        assert finalized.projection_charge_applied is True
        assert finalized.lease_released is True
        await session.commit()

        state = await session.get(OrganizationBillingState, organization_id)
        assert state is not None
        assert state.projected_spendable_balance_usd == Decimal("18.8000000000")

        repeated = await finalize_routing_billing_event(
            session,
            billing_event(
                event_id="different-generated-id",
                organization_id=organization_id,
                request_id="request-once",
            ),
        )
        assert repeated.created is False
        assert repeated.projection_charge_applied is False
        assert repeated.lease_released is False
        assert repeated.event.id == "bill_event_once"
        await session.commit()

        await session.refresh(state)
        assert state.projected_spendable_balance_usd == Decimal("18.8000000000")


@pytest.mark.asyncio
async def test_canonical_event_rejects_divergent_duplicate_and_invalid_link(
    sqlite_sessions: SessionFactory,
) -> None:
    async with sqlite_sessions() as session:
        organization_id = await seed_organization(session, "event_conflict")
        first = billing_event(
            event_id="bill_conflict",
            organization_id=organization_id,
            request_id="request-conflict",
        )
        result = await finalize_routing_billing_event(session, first)
        assert result.created is True
        await session.commit()

        with pytest.raises(BillingRecordConflictError, match="router_fee_usd"):
            await finalize_routing_billing_event(
                session,
                billing_event(
                    event_id="bill_conflict_other",
                    organization_id=organization_id,
                    request_id="request-conflict",
                    router_fee="0.3000000000",
                ),
            )

        conflicting_trace = billing_event(
            event_id="bill_conflict_trace",
            organization_id=organization_id,
            request_id="request-conflict",
        )
        conflicting_trace.provider_request_id = "different-provider-request"
        with pytest.raises(BillingRecordConflictError, match="provider_request_id"):
            await finalize_routing_billing_event(session, conflicting_trace)

        session.add(
            RoutingRequest(
                id="routing-row",
                organization_id=organization_id,
                request_id="different-request",
                stream=False,
                status="completed",
                message_count=1,
                has_tools=False,
                received_at=NOW,
            )
        )
        await session.commit()
        with pytest.raises(BillingRecordConflictError, match="different request"):
            await finalize_routing_billing_event(
                session,
                billing_event(
                    event_id="bad-link",
                    organization_id=organization_id,
                    request_id="request-link",
                    routing_request_id="routing-row",
                ),
            )


@pytest.mark.asyncio
async def test_canonical_event_attaches_late_routing_row_idempotently(
    sqlite_sessions: SessionFactory,
) -> None:
    async with sqlite_sessions() as session:
        organization_id = await seed_organization(session, "event_attach")
        first = await finalize_routing_billing_event(
            session,
            billing_event(
                event_id="bill_attach",
                organization_id=organization_id,
                request_id="request-attach",
            ),
        )
        assert first.event.routing_request_id is None
        await session.commit()

        session.add(
            RoutingRequest(
                id="routing-attach",
                organization_id=organization_id,
                request_id="request-attach",
                billing_policy_version="savings_v1",
                billing_terminal_outcome="completed",
                billing_provider_attempts=first.event.provider_attempts,
                admitted_at=NOW,
                completed_at=NOW + timedelta(seconds=5),
                stream=False,
                status="completed",
                message_count=1,
                has_tools=False,
                received_at=NOW,
            )
        )
        await session.commit()
        attached = await attach_routing_billing_event_to_request(
            session,
            organization_id=organization_id,
            request_id="request-attach",
            routing_request_id="routing-attach",
        )
        assert attached is True
        assert first.event.routing_request_id == "routing-attach"
