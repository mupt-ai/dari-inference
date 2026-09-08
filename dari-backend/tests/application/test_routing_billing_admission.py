from __future__ import annotations

from decimal import Decimal

import pytest

from agent_host.application import (
    RoutingBillingAdmissionDeniedError,
    RoutingBillingAdmissionService,
    RoutingBillingService,
)
from agent_host.db import RoutingRequestLease

from billing_repository_test_support import (
    SessionFactory,
    seed_organization,
    sqlite_sessions as sqlite_sessions,
)


def _service(
    sessions: SessionFactory,
    *,
    policy: str = "savings_v1",
) -> RoutingBillingAdmissionService:
    return RoutingBillingAdmissionService(
        session_factory=sessions,
        billing=RoutingBillingService(deployment_policy=policy),
    )


@pytest.mark.asyncio
async def test_active_inference_acquires_and_reuses_one_lease(
    sqlite_sessions: SessionFactory,
) -> None:
    async with sqlite_sessions() as session:
        organization_id = await seed_organization(
            session,
            "active-admission",
            billing_active=True,
        )
    service = _service(sqlite_sessions)

    first = await service.admit(
        organization_id=organization_id,
        request_id="request",
        kind="routed_inference",
    )
    repeated = await service.admit(
        organization_id=organization_id,
        request_id="request",
        kind="routed_inference",
    )

    assert first.billing_policy_version == "savings_v1"
    assert repeated == first
    async with sqlite_sessions() as session:
        lease = await session.get(RoutingRequestLease, "request")
        assert lease is not None
        assert lease.counts_toward_concurrency is True


@pytest.mark.asyncio
async def test_auto_router_selection_is_gated_on_balance_without_a_concurrency_slot(
    sqlite_sessions: SessionFactory,
) -> None:
    async with sqlite_sessions() as session:
        unfunded_id = await seed_organization(
            session,
            "selection-unfunded",
            balance=Decimal("0"),
            billing_active=True,
        )
        funded_id = await seed_organization(
            session, "selection-funded", billing_active=True
        )
    service = _service(sqlite_sessions)

    with pytest.raises(RoutingBillingAdmissionDeniedError) as denied:
        await service.admit(
            organization_id=unfunded_id,
            request_id="selection-unfunded",
            kind="auto_router_selection",
        )
    admitted = await service.admit(
        organization_id=funded_id,
        request_id="selection-funded",
        kind="auto_router_selection",
    )

    assert denied.value.detail.code == "credits_exhausted"
    assert admitted.billing_policy_version == "savings_v1"
    async with sqlite_sessions() as session:
        assert await session.get(RoutingRequestLease, "selection-unfunded") is None
        lease = await session.get(RoutingRequestLease, "selection-funded")
        assert lease is not None
        assert lease.counts_toward_concurrency is False


@pytest.mark.asyncio
async def test_global_kill_switch_and_unactivated_org_use_legacy_path(
    sqlite_sessions: SessionFactory,
) -> None:
    async with sqlite_sessions() as session:
        active_id = await seed_organization(
            session, "active-kill-switch", billing_active=True
        )
        unactivated_id = await seed_organization(
            session, "unactivated"
        )

    killed = await _service(sqlite_sessions, policy="legacy").admit(
        organization_id=active_id,
        request_id="killed",
        kind="routed_inference",
    )
    unactivated = await _service(sqlite_sessions).admit(
        organization_id=unactivated_id,
        request_id="unactivated",
        kind="routed_inference",
    )
    assert killed.billing_policy_version == "legacy"
    assert unactivated.billing_policy_version == "legacy"
    async with sqlite_sessions() as session:
        assert await session.get(RoutingRequestLease, "killed") is None
        assert await session.get(RoutingRequestLease, "unactivated") is None


@pytest.mark.asyncio
async def test_denial_returns_the_stable_contract(
    sqlite_sessions: SessionFactory,
) -> None:
    async with sqlite_sessions() as session:
        organization_id = await seed_organization(
            session,
            "denied-admission",
            balance=Decimal("0"),
            billing_active=True,
        )
    service = _service(sqlite_sessions)

    with pytest.raises(RoutingBillingAdmissionDeniedError) as first:
        await service.admit(
            organization_id=organization_id,
            request_id="denied-one",
            kind="routed_inference",
        )
    with pytest.raises(RoutingBillingAdmissionDeniedError) as repeated:
        await service.admit(
            organization_id=organization_id,
            request_id="denied-two",
            kind="routed_inference",
        )

    assert first.value.detail.model_dump(exclude_none=True) == {
        "code": "credits_exhausted",
        "message": "Organization credits are exhausted.",
        "action": "add_credits",
    }
    assert repeated.value.detail == first.value.detail
    assert first.value.organization_id == organization_id
