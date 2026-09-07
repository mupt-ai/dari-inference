from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from agent_host.db import (
    OrganizationBillingState,
    acquire_routing_request_lease,
)

from billing_repository_test_support import (
    SessionFactory,
    seed_organization,
    sqlite_sessions as sqlite_sessions,
)


@pytest.mark.asyncio
async def test_drain_only_lease_still_obeys_admission_and_risk_blocks(
    sqlite_sessions: SessionFactory,
) -> None:
    async with sqlite_sessions() as session:
        exhausted_org = await seed_organization(
            session,
            "drain_only_exhausted",
            projected_balance=Decimal("0"),
            admission_ready=True,
        )
        exhausted = await acquire_routing_request_lease(
            session,
            organization_id=exhausted_org,
            request_id="drain-only-exhausted",
            lease_duration=timedelta(minutes=35),
            counts_toward_concurrency=False,
        )
        assert exhausted.outcome == "denied"
        assert exhausted.denial_reason == "credits_exhausted"

        risk_org = await seed_organization(
            session,
            "drain_only_risk",
            projected_balance=Decimal("20"),
            admission_ready=True,
        )
        state = await session.get(OrganizationBillingState, risk_org)
        assert state is not None
        state.risk_block_reason = "operator_review"
        state.risk_blocked_at = datetime.now(tz=UTC)
        await session.flush()
        blocked = await acquire_routing_request_lease(
            session,
            organization_id=risk_org,
            request_id="drain-only-risk",
            lease_duration=timedelta(minutes=35),
            counts_toward_concurrency=False,
        )
        assert blocked.outcome == "denied"
        assert blocked.denial_reason == "billing_blocked"
