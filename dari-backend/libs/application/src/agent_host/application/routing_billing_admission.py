"""Low-latency savings-billing admission."""

from __future__ import annotations

from datetime import timedelta
from typing import Literal, Protocol

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agent_host.contracts import RoutingBillingAdmissionDeniedBody
from agent_host.db import (
    DeniedRoutingAdmission,
    OrganizationBillingStateNotFoundError,
    acquire_routing_request_lease,
    claim_admission_repair,
)
from agent_host.domain import (
    ROUTING_BILLING_ADMISSION_ACTION_BY_CODE,
    RoutingBillingAdmissionDenialCode,
)

from .routing_billing import RoutingBillingAdmissionStamp, RoutingBillingService


RoutingAdmissionKind = Literal["routed_inference", "auto_router_selection"]
ROUTING_REQUEST_LEASE_DURATION = timedelta(minutes=35)


class OrganizationBillingProvisioner(Protocol):
    """Refreshes an organization's billing state after a denial."""

    async def provision_organization(self, *, organization_id: str) -> None: ...


_DENIAL_PRESENTATION_BY_CODE: dict[
    RoutingBillingAdmissionDenialCode, tuple[str, int | None]
] = {
    "credits_exhausted": ("Organization credits are exhausted.", None),
    "billing_setup_pending": ("Billing setup is still in progress.", 15),
    "billing_blocked": ("Billing is temporarily blocked for this organization.", None),
    "concurrency_limited": (
        "The organization has reached its concurrent request limit.",
        1,
    ),
}


class RoutingBillingAdmissionDeniedError(PermissionError):
    """A stable request denial safe to return as HTTP 402."""

    def __init__(
        self,
        detail: RoutingBillingAdmissionDeniedBody,
        *,
        repair_claimed: bool,
        organization_id: str,
    ) -> None:
        super().__init__(detail.message)
        self.detail = detail
        self.repair_claimed = repair_claimed
        self.organization_id = organization_id


class RoutingBillingAdmissionService:
    """Stamp policy and atomically admit active savings-billing work."""

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        billing: RoutingBillingService,
        metronome_provisioner: OrganizationBillingProvisioner | None,
    ) -> None:
        self._session_factory = session_factory
        self._billing = billing
        self._metronome_provisioner = metronome_provisioner

    async def admit(
        self,
        *,
        organization_id: str,
        request_id: str,
        kind: RoutingAdmissionKind,
    ) -> RoutingBillingAdmissionStamp:
        """Admit once and durably rate-limit any follow-up balance repair."""
        async with self._session_factory() as session:
            stamp = await self._billing.stamp_admission(
                session, organization_id=organization_id
            )
            # Auto Router selections stay free: they are stamped so the policy
            # is known, but take no lease and are never gated on balance.
            if (
                stamp.billing_policy_version != "savings_v1"
                or kind == "auto_router_selection"
            ):
                await session.commit()
                return stamp
            try:
                result = await acquire_routing_request_lease(
                    session,
                    organization_id=organization_id,
                    request_id=request_id,
                    lease_duration=ROUTING_REQUEST_LEASE_DURATION,
                )
            except OrganizationBillingStateNotFoundError:
                result = DeniedRoutingAdmission(
                    outcome="denied", denial_reason="billing_setup_pending"
                )
            if not isinstance(result, DeniedRoutingAdmission):
                await session.commit()
                return RoutingBillingAdmissionStamp(
                    billing_policy_version=stamp.billing_policy_version,
                    admitted_at=result.acquired_at,
                )
            repair_claimed = False
            if (
                result.denial_reason in {"credits_exhausted", "billing_setup_pending"}
                and self._metronome_provisioner is not None
            ):
                try:
                    repair_claimed = await claim_admission_repair(
                        session, organization_id=organization_id
                    )
                except OrganizationBillingStateNotFoundError:
                    repair_claimed = False
            await session.commit()
        raise RoutingBillingAdmissionDeniedError(
            _denial_detail(result),
            repair_claimed=repair_claimed,
            organization_id=organization_id,
        )

    async def repair_best_effort(self, *, organization_id: str) -> None:
        """Run the already-rate-limited repair after the 402 response is sent."""
        if self._metronome_provisioner is not None:
            await self._metronome_provisioner.provision_organization(
                organization_id=organization_id
            )


def _denial_detail(result: DeniedRoutingAdmission) -> RoutingBillingAdmissionDeniedBody:
    code = result.denial_reason
    message, retry_after_seconds = _DENIAL_PRESENTATION_BY_CODE[code]
    return RoutingBillingAdmissionDeniedBody(
        code=code,
        message=message,
        action=ROUTING_BILLING_ADMISSION_ACTION_BY_CODE[code],
        retry_after_seconds=retry_after_seconds,
    )
