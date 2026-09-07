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
    RoutingLeaseAcquireResult,
    RoutingRequestLease,
    acquire_routing_request_lease,
    lock_organization_billing_state,
    reap_expired_routing_request_leases,
)

from billing_repository_postgres_test_support import (
    TEST_TIMEOUT_SECONDS,
    SessionFactory,
    acquire,
    cleanup,
    postgres_sessions as postgres_sessions,
    seed_orgs,
    wait_until_backend_is_lock_blocked,
    wait_until_database_time,
)


@pytest.mark.asyncio
async def test_postgres_concurrent_admission_never_exceeds_limit(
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
    try:
        results = await asyncio.wait_for(
            asyncio.gather(
                *[
                    acquire(
                        session_factory,
                        organization_id=organization_id,
                        request_id=f"request-{index}-{uuid.uuid4().hex}",
                    )
                    for index in range(24)
                ]
            ),
            timeout=20,
        )
        assert sum(result.outcome != "denied" for result in results) == 3
        async with session_factory() as session:
            count = await session.scalar(
                select(func.count())
                .select_from(RoutingRequestLease)
                .where(RoutingRequestLease.organization_id == organization_id)
            )
            assert count == 3
    finally:
        await cleanup(session_factory, identities)


@pytest.mark.asyncio
async def test_postgres_drain_only_leases_do_not_consume_concurrency_slots(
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
    try:

        async def acquire_drain_only(index: int) -> RoutingLeaseAcquireResult:
            async with session_factory() as session:
                result = await acquire_routing_request_lease(
                    session,
                    organization_id=organization_id,
                    request_id=f"drain-only-{index}-{uuid.uuid4().hex}",
                    lease_duration=timedelta(minutes=35),
                    counts_toward_concurrency=False,
                )
                await session.commit()
                return result

        drain_only = await asyncio.wait_for(
            asyncio.gather(*(acquire_drain_only(index) for index in range(64))),
            timeout=TEST_TIMEOUT_SECONDS,
        )
        assert all(result.outcome == "acquired" for result in drain_only)
        assert {result.active_count for result in drain_only} == {0}

        counting = await asyncio.wait_for(
            asyncio.gather(
                *(
                    acquire(
                        session_factory,
                        organization_id=organization_id,
                        request_id=f"counting-after-drain-{index}-{uuid.uuid4().hex}",
                    )
                    for index in range(24)
                )
            ),
            timeout=TEST_TIMEOUT_SECONDS,
        )
        assert sum(result.outcome == "acquired" for result in counting) == 3
        assert sum(result.outcome == "denied" for result in counting) == 21

        async with session_factory() as session:
            drain_count = await session.scalar(
                select(func.count())
                .select_from(RoutingRequestLease)
                .where(
                    RoutingRequestLease.organization_id == organization_id,
                    RoutingRequestLease.counts_toward_concurrency.is_(False),
                )
            )
            counting_count = await session.scalar(
                select(func.count())
                .select_from(RoutingRequestLease)
                .where(
                    RoutingRequestLease.organization_id == organization_id,
                    RoutingRequestLease.counts_toward_concurrency.is_(True),
                )
            )
            assert drain_count == 64
            assert counting_count == 3
    finally:
        await cleanup(session_factory, identities)


@pytest.mark.asyncio
async def test_postgres_paid_reload_ready_admits_exactly_one_thousand_requests(
    postgres_sessions: SessionFactory,
) -> None:
    session_factory = postgres_sessions
    identities = await seed_orgs(
        session_factory,
        count=1,
        balance=Decimal("1000"),
        admission_ready=True,
    )
    organization_id = identities[0][0]
    try:
        async with session_factory() as session:
            state = await session.get(OrganizationBillingState, organization_id)
            assert state is not None
            state.stripe_customer_id = f"cus_{uuid.uuid4().hex}"
            state.last_successful_payment_at = datetime.now(tz=UTC)
            state.auto_reload_requested = True
            state.auto_reload_operational_status = "enabled"
            await session.commit()

        results = await asyncio.wait_for(
            asyncio.gather(
                *[
                    acquire(
                        session_factory,
                        organization_id=organization_id,
                        request_id=f"paid-request-{index}-{uuid.uuid4().hex}",
                    )
                    for index in range(1000)
                ]
            ),
            timeout=120,
        )
        assert all(result.outcome == "acquired" for result in results)
        assert {result.active_count for result in results} == set(range(1, 1001))

        overflow = await acquire(
            session_factory,
            organization_id=organization_id,
            request_id=f"paid-overflow-{uuid.uuid4().hex}",
        )
        assert overflow.outcome == "denied"
        assert overflow.denial_reason == "concurrency_limited"
    finally:
        await cleanup(session_factory, identities)


@pytest.mark.asyncio
async def test_postgres_same_request_retry_consumes_one_slot(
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
    try:
        request_id = f"same-request-{uuid.uuid4().hex}"
        results = await asyncio.wait_for(
            asyncio.gather(
                *[
                    acquire(
                        session_factory,
                        organization_id=organization_id,
                        request_id=request_id,
                    )
                    for _ in range(16)
                ]
            ),
            timeout=20,
        )
        assert all(result.outcome != "denied" for result in results)
        assert sum(result.outcome == "acquired" for result in results) == 1
        async with session_factory() as session:
            count = await session.scalar(
                select(func.count())
                .select_from(RoutingRequestLease)
                .where(RoutingRequestLease.organization_id == organization_id)
            )
            assert count == 1
    finally:
        await cleanup(session_factory, identities)


@pytest.mark.asyncio
async def test_postgres_cross_org_request_collision_has_one_winner(
    postgres_sessions: SessionFactory,
) -> None:
    session_factory = postgres_sessions
    identities = await seed_orgs(
        session_factory,
        count=2,
        balance=Decimal("20"),
        admission_ready=True,
    )
    request_id = f"cross-org-{uuid.uuid4().hex}"
    try:
        results = await asyncio.wait_for(
            asyncio.gather(
                *[
                    acquire(
                        session_factory,
                        organization_id=organization_id,
                        request_id=request_id,
                    )
                    for organization_id, _ in identities
                ],
                return_exceptions=True,
            ),
            timeout=20,
        )
        assert sum(not isinstance(result, BaseException) for result in results) == 1
        assert (
            sum(isinstance(result, BillingRecordConflictError) for result in results)
            == 1
        )
    finally:
        await cleanup(session_factory, identities)


@pytest.mark.asyncio
async def test_postgres_reaper_racing_expired_reacquisition_keeps_live_leases(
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
    request_ids = [f"reaper-race-{index}-{uuid.uuid4().hex}" for index in range(12)]
    now = datetime.now(tz=UTC)
    try:
        async with session_factory() as session:
            state = await session.get(OrganizationBillingState, organization_id)
            assert state is not None
            state.concurrency_limit_override = len(request_ids)
            for request_id in request_ids:
                session.add(
                    RoutingRequestLease(
                        request_id=request_id,
                        organization_id=organization_id,
                        expires_at=now - timedelta(minutes=1),
                    )
                )
            await session.commit()

        async def reap_once() -> int:
            async with session_factory() as session:
                count = await reap_expired_routing_request_leases(
                    session,
                    limit=1,
                )
                await session.commit()
                return count

        operations = await asyncio.wait_for(
            asyncio.gather(
                *[
                    operation
                    for request_id in request_ids
                    for operation in (
                        reap_once(),
                        acquire(
                            session_factory,
                            organization_id=organization_id,
                            request_id=request_id,
                        ),
                    )
                ]
            ),
            timeout=TEST_TIMEOUT_SECONDS,
        )
        reaper_results = operations[::2]
        acquire_results = operations[1::2]
        assert 0 <= sum(reaper_results) <= len(request_ids)
        assert all(result.outcome != "denied" for result in acquire_results)
        assert all(result.outcome == "acquired" for result in acquire_results)

        async with session_factory() as session:
            live_leases = (
                await session.scalars(
                    select(RoutingRequestLease).where(
                        RoutingRequestLease.request_id.in_(request_ids)
                    )
                )
            ).all()
            assert len(live_leases) == len(request_ids)
            assert all(
                lease.expires_at.astimezone(UTC) > datetime.now(tz=UTC)
                for lease in live_leases
            )
    finally:
        await cleanup(session_factory, identities)


@pytest.mark.asyncio
async def test_postgres_billing_state_lock_blocks_second_transaction(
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
    secondacquired = asyncio.Event()
    try:
        async with session_factory() as first_session:
            await lock_organization_billing_state(
                first_session,
                organization_id=organization_id,
            )

            async def lock_second() -> None:
                async with session_factory() as second_session:
                    await lock_organization_billing_state(
                        second_session,
                        organization_id=organization_id,
                    )
                    secondacquired.set()
                    await second_session.commit()

            task = asyncio.create_task(lock_second())
            await asyncio.sleep(0.1)
            assert secondacquired.is_set() is False
            await first_session.commit()
            await asyncio.wait_for(task, timeout=5)
            assert secondacquired.is_set() is True
    finally:
        await cleanup(session_factory, identities)


@pytest.mark.asyncio
async def test_postgres_admission_uses_wall_time_after_blocked_expiry(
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
    backend_pid: asyncio.Future[int] = asyncio.get_running_loop().create_future()
    try:
        async with session_factory() as lock_holder:
            state = await lock_organization_billing_state(
                lock_holder,
                organization_id=organization_id,
            )

            async def acquire_after_lock() -> RoutingLeaseAcquireResult:
                async with session_factory() as contender:
                    pid = await contender.scalar(select(func.pg_backend_pid()))
                    assert isinstance(pid, int)
                    backend_pid.set_result(pid)
                    result = await acquire_routing_request_lease(
                        contender,
                        organization_id=organization_id,
                        request_id=f"post-expiry-{uuid.uuid4().hex}",
                        lease_duration=timedelta(minutes=31),
                    )
                    await contender.commit()
                    return result

            task = asyncio.create_task(acquire_after_lock())
            pid = await asyncio.wait_for(backend_pid, timeout=5)
            await wait_until_backend_is_lock_blocked(
                session_factory,
                backend_pid=pid,
            )

            wall_now = await lock_holder.scalar(select(func.clock_timestamp()))
            assert isinstance(wall_now, datetime)
            expiry = wall_now + timedelta(milliseconds=250)
            state.next_known_expiry_at = expiry
            await lock_holder.flush()
            await wait_until_database_time(session_factory, expiry)
            assert task.done() is False
            await lock_holder.commit()

            result = await asyncio.wait_for(task, timeout=5)
            assert result.outcome == "denied"
            assert result.denial_reason == "credits_exhausted"
    finally:
        if "task" in locals():
            if not task.done():
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        await cleanup(session_factory, identities)
