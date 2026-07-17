"""Authorization policy for organization invitations and role changes."""

from agent_host.domain import OrganizationRole

from .errors import OrganizationPermissionError


def require_invitation_role_permission(
    *,
    actor_user_id: str,
    actor_role: OrganizationRole,
    invited_role: OrganizationRole,
) -> None:
    """Allow Admin invitations up to Admin and Owner invitations to any role."""
    if actor_role == OrganizationRole.OWNER:
        return
    if actor_role == OrganizationRole.ADMIN and invited_role != OrganizationRole.OWNER:
        return
    raise OrganizationPermissionError(
        f"User {actor_user_id!r} cannot invite an organization member "
        f"with role {invited_role.value!r}."
    )


def require_role_change_permission(
    *,
    actor_user_id: str,
    actor_role: OrganizationRole,
    target_user_id: str,
    current_role: OrganizationRole,
    new_role: OrganizationRole,
) -> None:
    """Enforce the Owner/Admin role-management matrix."""
    if current_role == new_role:
        return
    if actor_role == OrganizationRole.OWNER:
        return
    admin_can_promote_member = (
        actor_role == OrganizationRole.ADMIN
        and current_role == OrganizationRole.MEMBER
        and new_role == OrganizationRole.ADMIN
    )
    admin_can_demote_self = (
        actor_role == OrganizationRole.ADMIN
        and actor_user_id == target_user_id
        and current_role == OrganizationRole.ADMIN
        and new_role == OrganizationRole.MEMBER
    )
    if admin_can_promote_member or admin_can_demote_self:
        return
    raise OrganizationPermissionError(
        f"User {actor_user_id!r} cannot change member {target_user_id!r} "
        f"from {current_role.value!r} to {new_role.value!r}."
    )
