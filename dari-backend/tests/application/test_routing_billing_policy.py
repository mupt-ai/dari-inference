from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.application import RoutingBillingService
from agent_host.db import OrganizationBillingState

from billing_repository_test_support import (
    SessionFactory,
    seed_organization,
    sqlite_sessions as sqlite_sessions,
)

NOW = datetime(2026, 8, 31, 12, tzinfo=UTC)


async def _mark_organization_active(
    session: AsyncSession,
    organization_id: str,
) -> None:
    state = await session.get(OrganizationBillingState, organization_id)
    assert state is not None
    state.billing_policy_version = "savings_v1"
    state.activated_at = NOW
    await session.flush()


def test_deployment_policy_version_is_the_global_policy() -> None:
    service = RoutingBillingService(deployment_policy="savings_v1")

    assert service.deployment_policy == "savings_v1"
    assert RoutingBillingService(deployment_policy="legacy").deployment_policy == "legacy"


@pytest.mark.asyncio
async def test_active_deployment_requires_the_organization_policy_stamp(
    sqlite_sessions: SessionFactory,
) -> None:
    async with sqlite_sessions() as session:
        organization_id = await seed_organization(session, "organization_policy")
        service = RoutingBillingService(deployment_policy="savings_v1")

        assert (
            await service.organization_policy(session, organization_id=organization_id)
            == "legacy"
        )
        await _mark_organization_active(session, organization_id)

        stamp = await service.stamp_admission(
            session,
            organization_id=organization_id,
        )
        assert stamp.billing_policy_version == "savings_v1"
        assert (
            await service.organization_policy(session, organization_id=organization_id)
            == "savings_v1"
        )
