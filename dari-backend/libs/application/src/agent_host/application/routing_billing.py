"""Routing billing policy stamps for request admission."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.db import OrganizationBillingState, billing_database_wall_clock_now
from agent_host.domain import (
    BILLING_POLICY_VERSION_LEGACY,
    BillingPolicyVersion,
)

@dataclass(frozen=True, slots=True)
class RoutingBillingAdmissionStamp:
    billing_policy_version: BillingPolicyVersion
    admitted_at: datetime


class RoutingBillingService:
    """Own the deployment policy version and per-organization policy stamps."""

    def __init__(
        self,
        *,
        deployment_policy: BillingPolicyVersion,
    ) -> None:
        self._deployment_policy = deployment_policy

    async def stamp_admission(
        self,
        session: AsyncSession,
        *,
        organization_id: str,
    ) -> RoutingBillingAdmissionStamp:
        admitted_at = await billing_database_wall_clock_now(session)
        state = await session.scalar(
            select(OrganizationBillingState)
            .where(OrganizationBillingState.organization_id == organization_id)
            .with_for_update()
        )
        return RoutingBillingAdmissionStamp(
            billing_policy_version=self._organization_policy_from_state(state),
            admitted_at=admitted_at,
        )

    async def organization_policy(
        self,
        session: AsyncSession,
        *,
        organization_id: str,
    ) -> BillingPolicyVersion:
        """Resolve the deployment kill switch plus the organization's stamp."""
        state = await session.get(OrganizationBillingState, organization_id)
        return self._organization_policy_from_state(state)

    @property
    def deployment_policy(self) -> BillingPolicyVersion:
        """The policy this deployment stamps on activated organizations."""
        return self._deployment_policy

    def _organization_policy_from_state(
        self,
        state: OrganizationBillingState | None,
    ) -> BillingPolicyVersion:
        # Activation is per organization and happens once. After that, every
        # activated organization follows the deployment's policy version, so a
        # later version change needs no re-activation.
        if (
            self._deployment_policy != BILLING_POLICY_VERSION_LEGACY
            and state is not None
            and state.billing_policy_version != BILLING_POLICY_VERSION_LEGACY
        ):
            return self._deployment_policy
        return BILLING_POLICY_VERSION_LEGACY
