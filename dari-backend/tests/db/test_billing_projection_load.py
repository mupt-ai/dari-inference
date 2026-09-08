from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from decimal import Decimal
from time import perf_counter
import uuid

import pytest

from agent_host.db import OrganizationBillingState

from billing_repository_postgres_test_support import (
    TEST_TIMEOUT_SECONDS,
    SessionFactory,
    acquire,
    billing_event,
    cleanup,
    finalize,
    postgres_sessions as postgres_sessions,
    seed_orgs,
)


@pytest.mark.asyncio
async def test_postgres_parallel_finalization_is_linearizable(
    postgres_sessions: SessionFactory,
    record_property,
) -> None:
    """High parallel load charges the balance exactly once per request."""
    session_factory = postgres_sessions
    parallel_requests = 32
    starting_balance = Decimal("2.5")
    identities = await seed_orgs(
        session_factory,
        count=1,
        balance=starting_balance,
        with_stripe_customer=True,
        billing_active=True,
    )
    organization_id = identities[0][0]
    admitted_at = datetime.now(tz=UTC)
    request_ids = [
        f"parallel-finalize-{index}-{uuid.uuid4().hex}"
        for index in range(parallel_requests)
    ]
    try:
        async with session_factory() as session:
            state = await session.get(OrganizationBillingState, organization_id)
            assert state is not None
            state.last_successful_payment_at = admitted_at
            state.auto_reload_requested = True
            state.auto_reload_operational_status = "enabled"
            await session.commit()

        acquire_started = perf_counter()
        admissions = await asyncio.wait_for(
            asyncio.gather(
                *(
                    acquire(
                        session_factory,
                        organization_id=organization_id,
                        request_id=request_id,
                    )
                    for request_id in request_ids
                )
            ),
            timeout=TEST_TIMEOUT_SECONDS,
        )
        acquire_elapsed = perf_counter() - acquire_started
        assert all(result.outcome == "acquired" for result in admissions)
        assert {result.effective_limit for result in admissions} == {1_000}

        finalize_started = perf_counter()
        finalizations = await asyncio.wait_for(
            asyncio.gather(
                *(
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
                )
            ),
            timeout=TEST_TIMEOUT_SECONDS,
        )
        finalize_elapsed = perf_counter() - finalize_started

        assert all(result.created for result in finalizations)
        assert all(result.projection_charge_applied for result in finalizations)
        assert all(result.lease_released for result in finalizations)
        async with session_factory() as session:
            state = await session.get(OrganizationBillingState, organization_id)
            assert state is not None
            # 32 charges of 1.2 against 2.5 leave the exact overrun, not a floor.
            assert state.balance_usd == Decimal("-35.9")

        record_property("billing_org_lock_parallel_requests", parallel_requests)
        record_property("billing_org_lock_acquire_seconds", acquire_elapsed)
        record_property("billing_org_lock_finalize_seconds", finalize_elapsed)
    finally:
        await cleanup(session_factory, identities)
