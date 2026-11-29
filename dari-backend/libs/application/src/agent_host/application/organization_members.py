"""Active organization membership queries and role transitions."""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.contracts import (
    OrganizationMemberSummary,
    UpdateOrganizationMemberRoleRequest,
)
from agent_host.contracts.helpers.datetimes import normalize_utc
from agent_host.db import Organization, OrganizationMembership, User
from agent_host.domain import OrganizationRole

from .errors import (
    OrganizationMemberNotFoundError,
    OrganizationMemberRoleConflictError,
    OrganizationNotFoundError,
)
from .organization_role_policy import require_role_change_permission
from .organizations import OrganizationService


class OrganizationMemberService:
    """List active members and atomically apply membership-role policy."""

    def __init__(self, organization_service: OrganizationService) -> None:
        self._organization_service = organization_service

    async def list_members(
        self,
        session: AsyncSession,
        organization_id: str,
        *,
        user_id: str,
    ) -> list[OrganizationMemberSummary]:
        """Return all members of one accessible organization."""
        await self._organization_service.require_membership(
            session,
            organization_id=organization_id,
            user_id=user_id,
        )
        organization = await session.get(Organization, organization_id)
        if organization is None:
            raise OrganizationNotFoundError(
                f"Unknown organization {organization_id!r}."
            )
        result = await session.execute(
            select(OrganizationMembership, User)
            .join(User, User.id == OrganizationMembership.user_id)
            .where(OrganizationMembership.organization_id == organization_id)
            .order_by(OrganizationMembership.created_at.asc(), User.id.asc())
        )
        return [
            _build_member_summary(
                membership,
                member_user,
                personal_owner_user_id=organization.personal_owner_user_id,
            )
            for membership, member_user in result.all()
        ]

    async def update_role(
        self,
        session: AsyncSession,
        organization_id: str,
        member_user_id: str,
        request: UpdateOrganizationMemberRoleRequest,
        *,
        user_id: str,
    ) -> OrganizationMemberSummary:
        """Update one role while serializing all role changes for the organization."""
        organization = await _lock_active_organization(session, organization_id)
        actor_membership = await self._organization_service.require_membership(
            session,
            organization_id=organization_id,
            user_id=user_id,
        )
        target_membership = await session.get(
            OrganizationMembership,
            {"organization_id": organization_id, "user_id": member_user_id},
        )
        if target_membership is None:
            raise OrganizationMemberNotFoundError(
                f"Unknown member {member_user_id!r} in organization {organization_id!r}."
            )
        target_user = await session.get(User, member_user_id)
        if target_user is None:
            raise OrganizationMemberNotFoundError(
                f"Unknown member {member_user_id!r} in organization {organization_id!r}."
            )

        if target_membership.role != request.expected_role:
            raise OrganizationMemberRoleConflictError(
                f"The member's role changed from {request.expected_role.value!r} "
                f"to {target_membership.role.value!r}; refresh and try again."
            )
        require_role_change_permission(
            actor_user_id=user_id,
            actor_role=actor_membership.role,
            target_user_id=member_user_id,
            current_role=target_membership.role,
            new_role=request.role,
        )

        if target_membership.role == request.role:
            return _build_member_summary(
                target_membership,
                target_user,
                personal_owner_user_id=organization.personal_owner_user_id,
            )
        if (
            organization.personal_owner_user_id == member_user_id
            and request.role != OrganizationRole.OWNER
        ):
            raise OrganizationMemberRoleConflictError(
                "The designated personal organization owner must remain an owner."
            )
        if (
            target_membership.role == OrganizationRole.OWNER
            and request.role != OrganizationRole.OWNER
            and await _count_owners(session, organization_id) <= 1
        ):
            raise OrganizationMemberRoleConflictError(
                "Assign the Owner role to someone else before changing this role."
            )

        target_membership.role = request.role
        await session.commit()
        return _build_member_summary(
            target_membership,
            target_user,
            personal_owner_user_id=organization.personal_owner_user_id,
        )


async def _lock_active_organization(
    session: AsyncSession,
    organization_id: str,
) -> Organization:
    result = await session.execute(
        select(Organization)
        .where(
            Organization.id == organization_id,
            Organization.deleted_at.is_(None),
        )
        .with_for_update()
    )
    organization = result.scalar_one_or_none()
    if organization is None:
        raise OrganizationNotFoundError(f"Unknown organization {organization_id!r}.")
    return organization


async def _count_owners(session: AsyncSession, organization_id: str) -> int:
    count = await session.scalar(
        select(func.count())
        .select_from(OrganizationMembership)
        .where(
            OrganizationMembership.organization_id == organization_id,
            OrganizationMembership.role == OrganizationRole.OWNER,
        )
    )
    return int(count or 0)


def _build_member_summary(
    membership: OrganizationMembership,
    user: User,
    *,
    personal_owner_user_id: str | None,
) -> OrganizationMemberSummary:
    return OrganizationMemberSummary(
        user_id=user.id,
        email=user.email,
        phone=user.phone,
        display_name=user.display_name,
        role=membership.role,
        created_at=normalize_utc(membership.created_at),
        is_personal_owner=user.id == personal_owner_user_id,
    )
