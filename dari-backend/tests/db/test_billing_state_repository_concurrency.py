from __future__ import annotations

import asyncio
from datetime import datetime
from decimal import Decimal

import pytest

from agent_host.db import (
    OrganizationBillingState,
    apply_authoritative_balance_observation,
    billing_database_wall_clock_now,
    lock_organization_billing_state,
    snapshot_balance_projection,
)

from billing_repository_postgres_test_support import (
    TEST_TIMEOUT_SECONDS,
    SessionFactory,
    cleanup,
    postgres_sessions as postgres_sessions,
    seed_orgs,
)


@pytest.mark.asyncio
async def test_postgres_concurrent_observations_apply_only_the_newer_read(
    postgres_sessions: SessionFactory,
) -> None:
    session_factory = postgres_sessions
    identities = await seed_orgs(session_factory, count=1, balance=Decimal("20"))
    organization_id = identities[0][0]
    try:
        async with session_factory() as session:
            older = await snapshot_balance_projection(
                session,
                organization_id=organization_id,
            )
        async with session_factory() as session:
            newer = await snapshot_balance_projection(
                session,
                organization_id=organization_id,
            )

        async def observe(*, balance: Decimal, observed_at: datetime) -> bool:
            async with session_factory() as session:
                result = await apply_authoritative_balance_observation(
                    session,
                    organization_id=organization_id,
                    balance_usd=balance,
                    read_started_at=observed_at,
                )
                await session.commit()
                return result.accepted

        newer_result, older_result = await asyncio.wait_for(
            asyncio.gather(
                observe(balance=Decimal("12"), observed_at=newer),
                observe(balance=Decimal("8"), observed_at=older),
            ),
            timeout=TEST_TIMEOUT_SECONDS,
        )

        async with session_factory() as session:
            state = await session.get(OrganizationBillingState, organization_id)
            assert state is not None
            assert newer_result is True
            assert older_result is False
            assert state.projected_spendable_balance_usd == Decimal("12")
    finally:
        await cleanup(session_factory, identities)


@pytest.mark.asyncio
async def test_postgres_observation_cannot_erase_later_local_funding(
    postgres_sessions: SessionFactory,
) -> None:
    session_factory = postgres_sessions
    identities = await seed_orgs(session_factory, count=1, balance=Decimal("20"))
    organization_id = identities[0][0]
    try:
        async with session_factory() as session:
            snapshot = await snapshot_balance_projection(
                session,
                organization_id=organization_id,
            )

        async with session_factory() as session:
            state = await lock_organization_billing_state(
                session, organization_id=organization_id
            )
            state.projected_spendable_balance_usd = Decimal(
                state.projected_spendable_balance_usd
            ) + Decimal("10")
            state.last_local_increment_at = await billing_database_wall_clock_now(
                session
            )
            await session.commit()

        async with session_factory() as session:
            result = await apply_authoritative_balance_observation(
                session,
                organization_id=organization_id,
                balance_usd=Decimal("5"),
                read_started_at=snapshot,
            )
            await session.commit()

        assert result.accepted is False
        assert result.state.projected_spendable_balance_usd == Decimal("30")
        assert result.state.last_local_increment_at is not None
    finally:
        await cleanup(session_factory, identities)
