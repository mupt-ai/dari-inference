from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from agent_host.db import (
    OrganizationBillingState,
    RoutingRequestLease,
    acquire_routing_request_lease,
    reap_expired_routing_request_leases,
    release_routing_request_lease,
)
from agent_host.domain import (
    DEFAULT_RELOAD_READY_CONCURRENCY_LIMIT,
    DEFAULT_RESTRICTED_CONCURRENCY_LIMIT,
    MAX_BILLING_CONCURRENCY_LIMIT,
    effective_billing_concurrency_limit,
)

from billing_repository_test_support import (
    NOW,
    SessionFactory,
    seed_organization,
    sqlite_sessions as sqlite_sessions,
)


def test_concurrency_policy_requires_successful_payment_and_operational_reload() -> (
    None
):
    restricted = {
        "override": None,
        "has_successful_payment": False,
        "auto_reload_requested": False,
        "auto_reload_operational_status": "disabled",
        "risk_block_reason": None,
    }
    assert (
        effective_billing_concurrency_limit(**restricted)
        == DEFAULT_RESTRICTED_CONCURRENCY_LIMIT
    )
    reload_ready = {
        **restricted,
        "has_successful_payment": True,
        "auto_reload_requested": True,
        "auto_reload_operational_status": "enabled",
    }
    assert (
        effective_billing_concurrency_limit(**reload_ready)
        == DEFAULT_RELOAD_READY_CONCURRENCY_LIMIT
    )
    assert (
        effective_billing_concurrency_limit(
            **{**reload_ready, "risk_block_reason": "payment_dispute"}
        )
        == DEFAULT_RESTRICTED_CONCURRENCY_LIMIT
    )
    assert effective_billing_concurrency_limit(**{**restricted, "override": 17}) == 17
    with pytest.raises(ValueError, match="positive database integer"):
        effective_billing_concurrency_limit(**{**restricted, "override": 0})
    with pytest.raises(ValueError, match="positive database integer"):
        effective_billing_concurrency_limit(
            **{**restricted, "override": MAX_BILLING_CONCURRENCY_LIMIT + 1}
        )


@pytest.mark.asyncio
async def test_lease_limit_retry_release_and_reap(
    sqlite_sessions: SessionFactory,
) -> None:
    async with sqlite_sessions() as session:
        organization_id = await seed_organization(
            session, "leases", admission_ready=True
        )
        for index in range(DEFAULT_RESTRICTED_CONCURRENCY_LIMIT):
            result = await acquire_routing_request_lease(
                session,
                organization_id=organization_id,
                request_id=f"lease-{index}",
                lease_duration=timedelta(minutes=35),
            )
            assert result.outcome == "acquired"
            assert result.active_count == index + 1

        denied = await acquire_routing_request_lease(
            session,
            organization_id=organization_id,
            request_id="lease-denied",
            lease_duration=timedelta(minutes=35),
        )
        assert denied.outcome == "denied"
        assert denied.denial_reason == "concurrency_limited"

        retry = await acquire_routing_request_lease(
            session,
            organization_id=organization_id,
            request_id="lease-0",
            lease_duration=timedelta(minutes=35),
        )
        assert retry.outcome == "reused"
        assert await release_routing_request_lease(
            session,
            organization_id=organization_id,
            request_id="lease-0",
        )
        assert not await release_routing_request_lease(
            session,
            organization_id=organization_id,
            request_id="lease-0",
        )

        lease = await session.get(RoutingRequestLease, "lease-1")
        assert lease is not None
        lease.expires_at = datetime(2000, 1, 1, tzinfo=UTC)
        await session.flush()
        assert await reap_expired_routing_request_leases(session, limit=1) == 1


@pytest.mark.asyncio
async def test_drain_only_lease_does_not_consume_concurrency(
    sqlite_sessions: SessionFactory,
) -> None:
    async with sqlite_sessions() as session:
        organization_id = await seed_organization(
            session, "drain-only", admission_ready=True
        )
        for index in range(10):
            result = await acquire_routing_request_lease(
                session,
                organization_id=organization_id,
                request_id=f"selection-{index}",
                lease_duration=timedelta(minutes=35),
                counts_toward_concurrency=False,
            )
            assert result.outcome == "acquired"
            assert result.active_count == 0


@pytest.mark.asyncio
async def test_expired_funding_requires_fresh_balance_observation(
    sqlite_sessions: SessionFactory,
) -> None:
    async with sqlite_sessions() as session:
        organization_id = await seed_organization(
            session, "expired-funding", admission_ready=True
        )
        state = await session.get(OrganizationBillingState, organization_id)
        assert state is not None
        state.next_known_expiry_at = NOW
        state.metronome_balance_observed_at = NOW - timedelta(seconds=1)
        blocked = await acquire_routing_request_lease(
            session,
            organization_id=organization_id,
            request_id="expired",
            lease_duration=timedelta(minutes=35),
        )
        assert blocked.outcome == "denied"
        assert blocked.denial_reason == "credits_exhausted"
