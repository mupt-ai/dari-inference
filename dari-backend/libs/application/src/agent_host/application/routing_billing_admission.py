"""Low-latency savings-billing admission."""

from __future__ import annotations

from datetime import timedelta
from typing import Literal

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agent_host.contracts import RoutingBillingAdmissionDeniedBody
from agent_host.db import DeniedRoutingAdmission, acquire_routing_request_lease
from agent_host.domain import (
    ROUTING_BILLING_ADMISSION_ACTION_BY_CODE,
    RoutingBillingAdmissionDenialCode,
)

from .routing_billing import RoutingBillingAdmissionStamp, RoutingBillingService


RoutingAdmissionKind = Literal["routed_inference", "auto_router_selection"]
ROUTING_REQUEST_LEASE_DURATION = timedelta(minutes=35)


_DENIAL_MESSAGE_BY_CODE: dict[RoutingBillingAdmissionDenialCode, str] = {
    "credits_exhausted": "Organization credits are exhausted.",
    "billing_blocked": "Billing is temporarily blocked for this organization.",
    "concurrency_limited": "The organization has reached its concurrent request limit.",
}


class RoutingBillingAdmissionDeniedError(PermissionError):
    """A stable request denial safe to return as HTTP 402."""

    def __init__(
        self,
        detail: RoutingBillingAdmissionDeniedBody,
        *,
        organization_id: str,
    ) -> None:
        super().__init__(detail.message)
        self.detail = detail
        self.organization_id = organization_id


class RoutingBillingAdmissionService:
    """Stamp policy and atomically admit active savings-billing work."""

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        billing: RoutingBillingService,
    ) -> None:
        self._session_factory = session_factory
        self._billing = billing

    async def admit(
        self,
        *,
        organization_id: str,
        request_id: str,
        kind: RoutingAdmissionKind,
    ) -> RoutingBillingAdmissionStamp:
        """Stamp the request and, under savings billing, take its lease once."""
        async with self._session_factory() as session:
            stamp = await self._billing.stamp_admission(
                session, organization_id=organization_id
            )
            if stamp.billing_policy_version != "savings_v1":
                await session.commit()
                return stamp
            # Every savings request is gated on balance and risk. An Auto Router
            # selection holds no concurrency slot: the caller runs the provider
            # call itself, and its flat fee is finalized right after the decision.
            result = await acquire_routing_request_lease(
                session,
                organization_id=organization_id,
                request_id=request_id,
                lease_duration=ROUTING_REQUEST_LEASE_DURATION,
                counts_toward_concurrency=kind == "routed_inference",
            )
            await session.commit()
        if isinstance(result, DeniedRoutingAdmission):
            raise RoutingBillingAdmissionDeniedError(
                _denial_detail(result),
                organization_id=organization_id,
            )
        return RoutingBillingAdmissionStamp(
            billing_policy_version=stamp.billing_policy_version,
            admitted_at=result.acquired_at,
        )


def _denial_detail(result: DeniedRoutingAdmission) -> RoutingBillingAdmissionDeniedBody:
    code = result.denial_reason
    return RoutingBillingAdmissionDeniedBody(
        code=code,
        message=_DENIAL_MESSAGE_BY_CODE[code],
        action=ROUTING_BILLING_ADMISSION_ACTION_BY_CODE[code],
    )
