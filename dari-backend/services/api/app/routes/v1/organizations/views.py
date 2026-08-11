"""Organization, membership, invitation, and API key routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.application import (
    CostEventService,
    OrganizationAccessError,
    OrganizationApiKeyNotFoundError,
    OrganizationInvitationEmailError,
    OrganizationInvitationError,
    OrganizationMemberNotFoundError,
    OrganizationMemberRoleConflictError,
    OrganizationMemberService,
    OrganizationMembershipLimitExceededError,
    OrganizationNotFoundError,
    OrganizationPermissionError,
    OrganizationService,
)
from agent_host.contracts import (
    CreateOrganizationApiKeyPayload,
    CreateOrganizationApiKeyRequest,
    CreateOrganizationPayload,
    CreateOrganizationRequest,
    EnsureManagedCliApiKeyPayload,
    EnsureManagedCliApiKeyRequest,
    InviteOrganizationMemberPayload,
    InviteOrganizationMemberRequest,
    IssuedOrganizationApiKey,
    IssuedOrganizationApiKeyResponseBody,
    CostSummaryResponseBody,
    OrganizationApiKeyResponseBody,
    OrganizationApiKeysResponseBody,
    OrganizationInvitationResponseBody,
    OrganizationMemberResponseBody,
    OrganizationMembersResponseBody,
    OrganizationResponseBody,
    OrganizationsResponseBody,
    SetOrganizationApiKeyAttributionPayload,
    SetOrganizationApiKeyAttributionRequest,
    UpdateOrganizationMemberRolePayload,
    UpdateOrganizationMemberRoleRequest,
    UpdateOrganizationPayload,
    UpdateOrganizationRequest,
)
from app.dependencies import (
    OrganizationRouteAuthContext,
    get_cost_event_service,
    get_current_user_id,
    get_db_session,
    get_organization_member_service,
    get_organization_route_auth_context,
    get_organization_service,
)
from app.routes.v1.costs.translation import build_cost_summary_response

router = APIRouter(prefix="/organizations", tags=["organizations"])


@router.get("", response_model=OrganizationsResponseBody)
async def list_organizations(
    session: AsyncSession = Depends(get_db_session),
    user_id: str = Depends(get_current_user_id),
    organization_service: OrganizationService = Depends(get_organization_service),
) -> OrganizationsResponseBody:
    """List the organizations visible to the current user."""
    organizations = await organization_service.list_organizations(session, user_id)
    return OrganizationsResponseBody(
        organizations=[
            OrganizationResponseBody.model_validate(item, from_attributes=True)
            for item in organizations
        ]
    )


@router.post(
    "",
    response_model=OrganizationResponseBody,
    status_code=status.HTTP_201_CREATED,
)
async def create_organization(
    payload: CreateOrganizationPayload,
    session: AsyncSession = Depends(get_db_session),
    user_id: str = Depends(get_current_user_id),
    organization_service: OrganizationService = Depends(get_organization_service),
) -> OrganizationResponseBody:
    """Create a new organization for the current user."""
    try:
        created = await organization_service.create_organization(
            session,
            CreateOrganizationRequest(name=payload.name),
            user_id=user_id,
        )
    except OrganizationMembershipLimitExceededError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (OrganizationAccessError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return OrganizationResponseBody.model_validate(created, from_attributes=True)


@router.post(
    "/invitations/{invitation_id}/accept",
    response_model=OrganizationResponseBody,
)
async def accept_invitation(
    invitation_id: str,
    session: AsyncSession = Depends(get_db_session),
    user_id: str = Depends(get_current_user_id),
    organization_service: OrganizationService = Depends(get_organization_service),
) -> OrganizationResponseBody:
    """Accept one pending organization invitation for the current user."""
    try:
        organization = await organization_service.accept_invitation(
            session,
            invitation_id,
            user_id=user_id,
        )
    except OrganizationInvitationError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except OrganizationMembershipLimitExceededError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except OrganizationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except OrganizationAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return OrganizationResponseBody.model_validate(organization, from_attributes=True)


@router.get(
    "/{organization_id}",
    response_model=OrganizationResponseBody,
)
async def get_organization(
    organization_id: str,
    session: AsyncSession = Depends(get_db_session),
    user_id: str = Depends(get_current_user_id),
    organization_service: OrganizationService = Depends(get_organization_service),
) -> OrganizationResponseBody:
    """Return one organization visible to a member or platform admin."""
    try:
        organization = await organization_service.get_organization(
            session,
            organization_id,
            user_id=user_id,
        )
    except OrganizationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except OrganizationAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return OrganizationResponseBody.model_validate(organization, from_attributes=True)


@router.patch(
    "/{organization_id}",
    response_model=OrganizationResponseBody,
)
async def update_organization(
    organization_id: str,
    payload: UpdateOrganizationPayload,
    session: AsyncSession = Depends(get_db_session),
    user_id: str = Depends(get_current_user_id),
    organization_service: OrganizationService = Depends(get_organization_service),
) -> OrganizationResponseBody:
    """Update one organization's display name. Owner only."""
    try:
        updated = await organization_service.update_organization(
            session,
            organization_id,
            UpdateOrganizationRequest(name=payload.name),
            user_id=user_id,
        )
    except OrganizationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OrganizationAccessError, OrganizationPermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return OrganizationResponseBody.model_validate(updated, from_attributes=True)


@router.delete(
    "/{organization_id}",
    response_model=OrganizationResponseBody,
)
async def delete_organization(
    organization_id: str,
    session: AsyncSession = Depends(get_db_session),
    user_id: str = Depends(get_current_user_id),
    organization_service: OrganizationService = Depends(get_organization_service),
) -> OrganizationResponseBody:
    """Soft-delete one organization. Owner only. Idempotent."""
    try:
        deleted = await organization_service.delete_organization(
            session,
            organization_id,
            user_id=user_id,
        )
    except OrganizationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except OrganizationAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except OrganizationPermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return OrganizationResponseBody.model_validate(deleted, from_attributes=True)


@router.get(
    "/{organization_id}/members",
    response_model=OrganizationMembersResponseBody,
)
async def list_members(
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    member_service: OrganizationMemberService = Depends(
        get_organization_member_service
    ),
) -> OrganizationMembersResponseBody:
    """List members of one accessible organization."""
    try:
        members = await member_service.list_members(
            session,
            org.organization_id,
            user_id=org.user_id,
        )
    except OrganizationNotFoundError as exc:
        raise HTTPException(
            status_code=404,
            detail="This organization is no longer available.",
        ) from exc
    except OrganizationAccessError as exc:
        raise HTTPException(
            status_code=403,
            detail="You don't have permission to view this organization's members.",
        ) from exc
    return OrganizationMembersResponseBody(
        members=[
            OrganizationMemberResponseBody.model_validate(member, from_attributes=True)
            for member in members
        ]
    )


@router.patch(
    "/{organization_id}/members/{member_user_id}",
    response_model=OrganizationMemberResponseBody,
)
async def update_member_role(
    member_user_id: str,
    payload: UpdateOrganizationMemberRolePayload,
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    member_service: OrganizationMemberService = Depends(
        get_organization_member_service
    ),
) -> OrganizationMemberResponseBody:
    """Change one active member's organization role."""
    try:
        member = await member_service.update_role(
            session,
            org.organization_id,
            member_user_id,
            UpdateOrganizationMemberRoleRequest(
                role=payload.role,
                expected_role=payload.expected_role,
            ),
            user_id=org.user_id,
        )
    except (OrganizationNotFoundError, OrganizationMemberNotFoundError) as exc:
        raise HTTPException(
            status_code=404,
            detail="This organization or member is no longer available.",
        ) from exc
    except (OrganizationAccessError, OrganizationPermissionError) as exc:
        raise HTTPException(
            status_code=403,
            detail="You don't have permission to change this member's role.",
        ) from exc
    except OrganizationMemberRoleConflictError as exc:
        raise HTTPException(
            status_code=409,
            detail=(
                "This role change is no longer allowed. "
                "Review the latest roles and try again."
            ),
        ) from exc
    return OrganizationMemberResponseBody.model_validate(member, from_attributes=True)


@router.post(
    "/{organization_id}/invitations",
    response_model=OrganizationInvitationResponseBody,
    status_code=status.HTTP_201_CREATED,
)
async def invite_member(
    payload: InviteOrganizationMemberPayload,
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    organization_service: OrganizationService = Depends(get_organization_service),
) -> OrganizationInvitationResponseBody:
    """Invite a user to an organization by email."""
    try:
        invitation = await organization_service.invite_member(
            session,
            org.organization_id,
            InviteOrganizationMemberRequest(
                email=payload.email,
                role=payload.role,
            ),
            user_id=org.user_id,
        )
    except OrganizationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except OrganizationAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except OrganizationPermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except OrganizationInvitationError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except OrganizationInvitationEmailError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return OrganizationInvitationResponseBody(
        id=invitation.id,
        email=invitation.email,
        role=invitation.role,
        created_at=invitation.created_at,
        accepted_at=invitation.accepted_at,
        revoked_at=invitation.revoked_at,
    )


@router.get(
    "/{organization_id}/api-keys",
    response_model=OrganizationApiKeysResponseBody,
)
async def list_api_keys(
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    organization_service: OrganizationService = Depends(get_organization_service),
) -> OrganizationApiKeysResponseBody:
    """List manual and managed org API keys."""
    try:
        api_keys = await organization_service.list_api_keys(
            session,
            org.organization_id,
            user_id=org.user_id,
        )
    except OrganizationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OrganizationAccessError, OrganizationPermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return OrganizationApiKeysResponseBody(
        api_keys=[
            OrganizationApiKeyResponseBody.model_validate(item, from_attributes=True)
            for item in api_keys
        ]
    )


@router.get(
    "/{organization_id}/usage",
    response_model=CostSummaryResponseBody,
)
async def get_organization_usage(
    organization_id: str,
    session: AsyncSession = Depends(get_db_session),
    user_id: str = Depends(get_current_user_id),
    organization_service: OrganizationService = Depends(get_organization_service),
    cost_event_service: CostEventService = Depends(get_cost_event_service),
) -> CostSummaryResponseBody:
    """Aggregate usage and credit balance for one dashboard-visible org."""
    try:
        await organization_service.require_membership(
            session,
            organization_id=organization_id,
            user_id=user_id,
        )
        summary = await cost_event_service.get_organization_cost_summary(
            session,
            organization_id=organization_id,
            principal_id=organization_id,
        )
    except OrganizationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except OrganizationAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return build_cost_summary_response(summary)


@router.post(
    "/{organization_id}/api-keys",
    response_model=IssuedOrganizationApiKeyResponseBody,
    status_code=status.HTTP_201_CREATED,
)
async def create_api_key(
    payload: CreateOrganizationApiKeyPayload,
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    organization_service: OrganizationService = Depends(get_organization_service),
) -> IssuedOrganizationApiKeyResponseBody:
    """Create a new manual org API key."""
    try:
        issued = await organization_service.create_api_key(
            session,
            org.organization_id,
            CreateOrganizationApiKeyRequest(
                label=payload.label,
                key_type=payload.key_type,
                expires_at=payload.expires_at,
            ),
            user_id=org.user_id,
        )
    except OrganizationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OrganizationAccessError, OrganizationPermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _build_issued_api_key_response(issued)


@router.delete(
    "/{organization_id}/api-keys/{api_key_id}",
    response_model=OrganizationApiKeyResponseBody,
)
async def revoke_api_key(
    api_key_id: str,
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    organization_service: OrganizationService = Depends(get_organization_service),
) -> OrganizationApiKeyResponseBody:
    """Revoke one org API key."""
    try:
        revoked = await organization_service.revoke_api_key(
            session,
            org.organization_id,
            api_key_id,
            user_id=org.user_id,
        )
    except OrganizationApiKeyNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except OrganizationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OrganizationAccessError, OrganizationPermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return OrganizationApiKeyResponseBody.model_validate(
        revoked,
        from_attributes=True,
    )


@router.put(
    "/{organization_id}/api-keys/{api_key_id}/attribution",
    response_model=OrganizationApiKeyResponseBody,
)
async def set_api_key_attribution(
    api_key_id: str,
    payload: SetOrganizationApiKeyAttributionPayload,
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    organization_service: OrganizationService = Depends(get_organization_service),
) -> OrganizationApiKeyResponseBody:
    """Assign or clear the team member administratively tied to one API key."""
    try:
        updated = await organization_service.set_api_key_attribution(
            session,
            org.organization_id,
            api_key_id,
            SetOrganizationApiKeyAttributionRequest(user_id=payload.user_id),
            user_id=org.user_id,
        )
    except OrganizationApiKeyNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except OrganizationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OrganizationAccessError, OrganizationPermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return OrganizationApiKeyResponseBody.model_validate(
        updated,
        from_attributes=True,
    )


@router.post(
    "/{organization_id}/managed-cli-key/ensure",
    response_model=IssuedOrganizationApiKeyResponseBody,
)
async def ensure_managed_cli_key(
    organization_id: str,
    payload: EnsureManagedCliApiKeyPayload,
    session: AsyncSession = Depends(get_db_session),
    user_id: str = Depends(get_current_user_id),
    organization_service: OrganizationService = Depends(get_organization_service),
) -> IssuedOrganizationApiKeyResponseBody:
    """Rotate and return the caller's managed CLI key for one org."""
    try:
        issued = await organization_service.ensure_managed_cli_api_key(
            session,
            organization_id,
            EnsureManagedCliApiKeyRequest(device_name=payload.device_name),
            user_id=user_id,
        )
    except OrganizationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except OrganizationAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return _build_issued_api_key_response(issued)


def _build_issued_api_key_response(
    item: IssuedOrganizationApiKey,
) -> IssuedOrganizationApiKeyResponseBody:
    response = OrganizationApiKeyResponseBody.model_validate(
        item.metadata,
        from_attributes=True,
    )
    return IssuedOrganizationApiKeyResponseBody(
        **response.model_dump(),
        api_key=item.api_key,
    )
