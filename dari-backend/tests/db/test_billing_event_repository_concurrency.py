from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from decimal import Decimal
import uuid

import pytest
from sqlalchemy import func, select

from agent_host.db import (
    BillingRecordConflictError,
    OrganizationBillingState,
    RoutingBillingEvent,
    RoutingRequestLease,
    attach_routing_billing_event_to_request,
)

from billing_repository_postgres_test_support import (
    TEST_TIMEOUT_SECONDS,
    SessionFactory,
    acquire,
    billing_event,
    cleanup,
    finalize,
    postgres_sessions as postgres_sessions,
    routing_request,
    seed_orgs,
)


@pytest.mark.asyncio
async def test_postgres_terminal_finalization_reopens_one_concurrency_slot(
    postgres_sessions: SessionFactory,
) -> None:
    session_factory = postgres_sessions
    identities = await seed_orgs(
        session_factory,
        count=1,
        balance=Decimal("20"),
        admission_ready=True,
    )
    organization_id = identities[0][0]
    request_ids = [f"slot-{index}-{uuid.uuid4().hex}" for index in range(4)]
    admitted_at = datetime.now(tz=UTC)
    try:
        first_three = await asyncio.gather(
            *(
                acquire(
                    session_factory,
                    organization_id=organization_id,
                    request_id=request_id,
                )
                for request_id in request_ids[:3]
            )
        )
        assert all(result.outcome == "acquired" for result in first_three)

        denied = await acquire(
            session_factory,
            organization_id=organization_id,
            request_id=request_ids[3],
        )
        assert denied.outcome == "denied"
        assert denied.denial_reason == "concurrency_limited"

        terminal = await finalize(
            session_factory,
            billing_event(
                event_id=f"event-{uuid.uuid4().hex}",
                organization_id=organization_id,
                request_id=request_ids[0],
                admitted_at=admitted_at,
            ),
        )
        assert terminal.lease_released is True

        retried = await acquire(
            session_factory,
            organization_id=organization_id,
            request_id=request_ids[3],
        )
        assert retried.outcome == "acquired"
        assert retried.active_count == 3
    finally:
        await cleanup(session_factory, identities)


@pytest.mark.asyncio
async def test_postgres_identical_finalizations_apply_every_side_effect_once(
    postgres_sessions: SessionFactory,
) -> None:
    session_factory = postgres_sessions
    identities = await seed_orgs(
        session_factory,
        count=1,
        balance=Decimal("20"),
        admission_ready=True,
    )
    organization_id = identities[0][0]
    request_id = f"identical-finalization-{uuid.uuid4().hex}"
    admitted_at = datetime.now(tz=UTC)
    try:
        lease = await acquire(
            session_factory,
            organization_id=organization_id,
            request_id=request_id,
        )
        assert lease.outcome == "acquired"

        results = await asyncio.wait_for(
            asyncio.gather(
                *[
                    finalize(
                        session_factory,
                        billing_event(
                            event_id=f"event-{index}-{uuid.uuid4().hex}",
                            organization_id=organization_id,
                            request_id=request_id,
                            admitted_at=admitted_at,
                        ),
                    )
                    for index in range(16)
                ]
            ),
            timeout=TEST_TIMEOUT_SECONDS,
        )

        assert sum(result.created for result in results) == 1
        assert sum(result.projection_charge_applied for result in results) == 1
        assert sum(result.lease_released for result in results) == 1
        assert len({result.event.id for result in results}) == 1

        async with session_factory() as session:
            event_count = await session.scalar(
                select(func.count())
                .select_from(RoutingBillingEvent)
                .where(RoutingBillingEvent.request_id == request_id)
            )
            lease_count = await session.scalar(
                select(func.count())
                .select_from(RoutingRequestLease)
                .where(RoutingRequestLease.request_id == request_id)
            )
            state = await session.get(OrganizationBillingState, organization_id)
            assert event_count == 1
            assert lease_count == 0
            assert state is not None
            assert state.projected_spendable_balance_usd == Decimal("18.8000000000")
    finally:
        await cleanup(session_factory, identities)


@pytest.mark.asyncio
async def test_postgres_divergent_finalization_race_keeps_one_winner(
    postgres_sessions: SessionFactory,
) -> None:
    session_factory = postgres_sessions
    starting_balance = Decimal("20")
    identities = await seed_orgs(
        session_factory,
        count=1,
        balance=starting_balance,
        admission_ready=True,
    )
    organization_id = identities[0][0]
    request_id = f"divergent-finalization-{uuid.uuid4().hex}"
    admitted_at = datetime.now(tz=UTC)
    try:
        await acquire(
            session_factory,
            organization_id=organization_id,
            request_id=request_id,
        )
        results = await asyncio.wait_for(
            asyncio.gather(
                finalize(
                    session_factory,
                    billing_event(
                        event_id=f"event-a-{uuid.uuid4().hex}",
                        organization_id=organization_id,
                        request_id=request_id,
                        admitted_at=admitted_at,
                        router_fee_usd=Decimal("0.2"),
                    ),
                ),
                finalize(
                    session_factory,
                    billing_event(
                        event_id=f"event-b-{uuid.uuid4().hex}",
                        organization_id=organization_id,
                        request_id=request_id,
                        admitted_at=admitted_at,
                        router_fee_usd=Decimal("0.3"),
                    ),
                ),
                return_exceptions=True,
            ),
            timeout=TEST_TIMEOUT_SECONDS,
        )
        successes = [
            result for result in results if not isinstance(result, BaseException)
        ]
        failures = [result for result in results if isinstance(result, BaseException)]
        assert len(successes) == 1
        assert len(failures) == 1
        assert isinstance(failures[0], BillingRecordConflictError)
        assert successes[0].created is True
        assert successes[0].projection_charge_applied is True
        assert successes[0].lease_released is True

        async with session_factory() as session:
            event = await session.scalar(
                select(RoutingBillingEvent).where(
                    RoutingBillingEvent.request_id == request_id
                )
            )
            state = await session.get(OrganizationBillingState, organization_id)
            lease = await session.get(RoutingRequestLease, request_id)
            assert event is not None
            assert state is not None
            assert lease is None
            assert state.projected_spendable_balance_usd == (
                starting_balance - Decimal(event.customer_charge_usd)
            )
    finally:
        await cleanup(session_factory, identities)


@pytest.mark.asyncio
async def test_postgres_distinct_finalizations_serialize_to_exact_floor(
    postgres_sessions: SessionFactory,
) -> None:
    session_factory = postgres_sessions
    identities = await seed_orgs(
        session_factory,
        count=1,
        balance=Decimal("2.5"),
    )
    organization_id = identities[0][0]
    admitted_at = datetime.now(tz=UTC)
    request_ids = [f"distinct-{index}-{uuid.uuid4().hex}" for index in range(8)]
    try:
        async with session_factory() as session:
            for request_id in request_ids:
                session.add(
                    RoutingRequestLease(
                        request_id=request_id,
                        organization_id=organization_id,
                        expires_at=admitted_at + timedelta(minutes=31),
                    )
                )
            await session.commit()

        results = await asyncio.wait_for(
            asyncio.gather(
                *[
                    finalize(
                        session_factory,
                        billing_event(
                            event_id=f"event-{request_id}",
                            organization_id=organization_id,
                            request_id=request_id,
                            admitted_at=admitted_at,
                        ),
                    )
                    for request_id in request_ids
                ]
            ),
            timeout=TEST_TIMEOUT_SECONDS,
        )
        assert all(result.created for result in results)
        assert all(result.projection_charge_applied for result in results)
        assert all(result.lease_released for result in results)

        async with session_factory() as session:
            state = await session.get(OrganizationBillingState, organization_id)
            event_count = await session.scalar(
                select(func.count())
                .select_from(RoutingBillingEvent)
                .where(RoutingBillingEvent.organization_id == organization_id)
            )
            lease_count = await session.scalar(
                select(func.count())
                .select_from(RoutingRequestLease)
                .where(RoutingRequestLease.organization_id == organization_id)
            )
            assert state is not None
            assert state.projected_spendable_balance_usd == Decimal("0E-10")
            assert event_count == len(request_ids)
            assert lease_count == 0
    finally:
        await cleanup(session_factory, identities)


@pytest.mark.asyncio
async def test_postgres_not_billable_finalization_releases_without_decrement(
    postgres_sessions: SessionFactory,
) -> None:
    session_factory = postgres_sessions
    starting_balance = Decimal("7")
    identities = await seed_orgs(
        session_factory,
        count=1,
        balance=starting_balance,
        admission_ready=True,
    )
    organization_id = identities[0][0]
    request_id = f"not-billable-{uuid.uuid4().hex}"
    admitted_at = datetime.now(tz=UTC)
    try:
        await acquire(
            session_factory,
            organization_id=organization_id,
            request_id=request_id,
        )
        result = await finalize(
            session_factory,
            billing_event(
                event_id=f"event-{uuid.uuid4().hex}",
                organization_id=organization_id,
                request_id=request_id,
                admitted_at=admitted_at,
                billable=False,
            ),
        )
        assert result.created is True
        assert result.projection_charge_applied is False
        assert result.lease_released is True

        async with session_factory() as session:
            state = await session.get(OrganizationBillingState, organization_id)
            event = await session.get(RoutingBillingEvent, result.event.id)
            lease = await session.get(RoutingRequestLease, request_id)
            assert state is not None
            assert state.projected_spendable_balance_usd == Decimal("7.0000000000")
            assert event is not None
            assert event.delivery_status == "not_billable"
            assert event.customer_charge_usd == Decimal("0E-10")
            assert lease is None
    finally:
        await cleanup(session_factory, identities)


@pytest.mark.asyncio
async def test_postgres_event_and_routing_report_both_arrival_orders_link(
    postgres_sessions: SessionFactory,
) -> None:
    session_factory = postgres_sessions
    identities = await seed_orgs(
        session_factory,
        count=1,
        balance=Decimal("20"),
    )
    organization_id = identities[0][0]
    admitted_at = datetime.now(tz=UTC)
    event_first_request_id = f"event-first-{uuid.uuid4().hex}"
    event_first_row_id = f"routing-{uuid.uuid4().hex}"
    report_first_request_id = f"report-first-{uuid.uuid4().hex}"
    report_first_row_id = f"routing-{uuid.uuid4().hex}"
    try:
        event_first = await finalize(
            session_factory,
            billing_event(
                event_id=f"event-{uuid.uuid4().hex}",
                organization_id=organization_id,
                request_id=event_first_request_id,
                admitted_at=admitted_at,
            ),
        )
        assert event_first.event.routing_request_id is None
        async with session_factory() as session:
            session.add(
                routing_request(
                    row_id=event_first_row_id,
                    organization_id=organization_id,
                    request_id=event_first_request_id,
                    admitted_at=admitted_at,
                )
            )
            await session.commit()
        async with session_factory() as session:
            assert await attach_routing_billing_event_to_request(
                session,
                organization_id=organization_id,
                request_id=event_first_request_id,
                routing_request_id=event_first_row_id,
            )
            await session.commit()

        async with session_factory() as session:
            session.add(
                routing_request(
                    row_id=report_first_row_id,
                    organization_id=organization_id,
                    request_id=report_first_request_id,
                    admitted_at=admitted_at,
                )
            )
            await session.commit()
        report_first = await finalize(
            session_factory,
            billing_event(
                event_id=f"event-{uuid.uuid4().hex}",
                organization_id=organization_id,
                request_id=report_first_request_id,
                admitted_at=admitted_at,
                routing_request_id=report_first_row_id,
            ),
        )
        assert report_first.event.routing_request_id == report_first_row_id

        async with session_factory() as session:
            linked_rows = (
                await session.scalars(
                    select(RoutingBillingEvent)
                    .where(
                        RoutingBillingEvent.request_id.in_(
                            (event_first_request_id, report_first_request_id)
                        )
                    )
                    .order_by(RoutingBillingEvent.request_id)
                )
            ).all()
            assert {row.routing_request_id for row in linked_rows} == {
                event_first_row_id,
                report_first_row_id,
            }
    finally:
        await cleanup(session_factory, identities)
