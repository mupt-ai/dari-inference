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


class _Provisioner:
    def __init__(self) -> None:
        self.organization_ids: list[str] = []

    async def provision_organization(self, *, organization_id: str) -> None:
        self.organization_ids.append(organization_id)


def _service(
    sessions: SessionFactory,
    *,
    mode: str = "active",
    provisioner=None,
) -> RoutingBillingAdmissionService:
    return RoutingBillingAdmissionService(
        session_factory=sessions,
        billing=RoutingBillingService(billing_mode=mode),
        metronome_provisioner=provisioner,
    )


@pytest.mark.asyncio
async def test_active_inference_acquires_and_reuses_one_lease(
    sqlite_sessions: SessionFactory,
) -> None:
    async with sqlite_sessions() as session:
        organization_id = await seed_organization(
            session,
            "active-admission",
            admission_ready=True,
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
async def test_auto_router_uses_a_non_counting_lease(
    sqlite_sessions: SessionFactory,
) -> None:
    async with sqlite_sessions() as session:
        organization_id = await seed_organization(
            session,
            "selection-admission",
            admission_ready=True,
            billing_active=True,
        )

    admitted = await _service(sqlite_sessions).admit(
        organization_id=organization_id,
        request_id="selection",
        kind="auto_router_selection",
    )

    assert admitted.billing_policy_version == "savings_v1"
    async with sqlite_sessions() as session:
        lease = await session.get(RoutingRequestLease, "selection")
        assert lease is not None
        assert lease.counts_toward_concurrency is False


@pytest.mark.asyncio
async def test_global_kill_switch_and_unactivated_org_use_legacy_path(
    sqlite_sessions: SessionFactory,
) -> None:
    async with sqlite_sessions() as session:
        active_id = await seed_organization(
            session, "active-kill-switch", admission_ready=True, billing_active=True
        )
        unactivated_id = await seed_organization(
            session, "unactivated", admission_ready=True
        )

    killed = await _service(sqlite_sessions, mode="legacy").admit(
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
async def test_denial_claims_one_repair_and_returns_stable_contract(
    sqlite_sessions: SessionFactory,
) -> None:
    async with sqlite_sessions() as session:
        organization_id = await seed_organization(
            session,
            "denied-admission",
            admission_ready=True,
            projected_balance=Decimal("0"),
            billing_active=True,
        )
    provisioner = _Provisioner()
    service = _service(sqlite_sessions, provisioner=provisioner)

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
    assert first.value.repair_claimed is True
    assert repeated.value.repair_claimed is False

    await service.repair_best_effort(organization_id=organization_id)
    assert provisioner.organization_ids == [organization_id]
