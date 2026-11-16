"""Dari Link apps: the organization's owners and admins register and manage
them on the Dari app, signed in or with an organization key.

Everything else in Link (consent, plans, connected apps) is the routing
gateway's, which stores it through ``app.routes.internal.link``.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.application.errors import (
    OrganizationAccessError,
    OrganizationNotFoundError,
)
from agent_host.application.link import (
    LinkGrantError,
    disable_link_app,
    list_link_apps,
    register_link_app,
    rotate_link_app_secret,
)
from agent_host.application.organizations import OrganizationService
from agent_host.contracts.link_api import (
    LinkAppDisableResponseBody,
    LinkAppRegisterPublicPayload,
    LinkRegisteredAppBody,
    LinkRegisteredAppsResponseBody,
)
from agent_host.db import LinkApp
from agent_host.domain import OrganizationRole
from app.dependencies import (
    OrganizationRouteAuthContext,
    get_db_session,
    get_organization_route_auth_context,
    get_organization_service,
)
from app.routes.internal.link import app_body

router = APIRouter(prefix="/organizations/{organization_id}/link", tags=["link"])


async def _require_admin(
    session: AsyncSession,
    organizations: OrganizationService,
    org: OrganizationRouteAuthContext,
) -> None:
    try:
        membership = await organizations.require_membership(
            session, organization_id=org.organization_id, user_id=org.user_id
        )
    except OrganizationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except OrganizationAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    if membership.role not in {OrganizationRole.OWNER, OrganizationRole.ADMIN}:
        raise HTTPException(
            status_code=403,
            detail="Only organization owners and admins manage Dari Link apps.",
        )


def _refused(exc: LinkGrantError) -> HTTPException:
    return HTTPException(status_code=400, detail=str(exc))


def _registered_app_body(
    app: LinkApp, client_secret: str | None = None
) -> LinkRegisteredAppBody:
    return LinkRegisteredAppBody(
        **app_body(app).model_dump(),
        created_at=app.created_at,
        disabled_at=app.disabled_at,
        client_secret=client_secret,
    )


@router.get("/apps", response_model=LinkRegisteredAppsResponseBody)
async def list_apps(
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    organizations: OrganizationService = Depends(get_organization_service),
) -> LinkRegisteredAppsResponseBody:
    """The apps this organization registered."""
    await _require_admin(session, organizations, org)
    return LinkRegisteredAppsResponseBody(
        apps=[
            _registered_app_body(app)
            for app in await list_link_apps(
                session, organization_id=org.organization_id
            )
        ]
    )


@router.post(
    "/apps",
    response_model=LinkRegisteredAppBody,
    status_code=status.HTTP_201_CREATED,
)
async def register_app(
    payload: LinkAppRegisterPublicPayload,
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    organizations: OrganizationService = Depends(get_organization_service),
) -> LinkRegisteredAppBody:
    """Register an app; a confidential one's client secret is returned once."""
    await _require_admin(session, organizations, org)
    try:
        app, client_secret = await register_link_app(
            session,
            organization_id=org.organization_id,
            user_id=org.user_id,
            name=payload.name.strip(),
            redirect_uris=payload.redirect_uris,
            confidential=payload.confidential,
        )
    except LinkGrantError as exc:
        raise _refused(exc) from exc
    return _registered_app_body(app, client_secret)


@router.delete("/apps/{client_id}", response_model=LinkAppDisableResponseBody)
async def disable_app(
    client_id: str,
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    organizations: OrganizationService = Depends(get_organization_service),
) -> LinkAppDisableResponseBody:
    """Disable an app: it is refused consent and tokens, and its grants end."""
    await _require_admin(session, organizations, org)
    if not await disable_link_app(
        session, organization_id=org.organization_id, client_id=client_id
    ):
        raise HTTPException(status_code=404, detail=f"No app {client_id}.")
    return LinkAppDisableResponseBody(client_id=client_id, disabled=True)


@router.post("/apps/{client_id}/secret", response_model=LinkRegisteredAppBody)
async def rotate_app_secret(
    client_id: str,
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    organizations: OrganizationService = Depends(get_organization_service),
) -> LinkRegisteredAppBody:
    """A new client secret for a confidential app, returned once; the old one stops."""
    await _require_admin(session, organizations, org)
    try:
        client_secret = await rotate_link_app_secret(
            session, organization_id=org.organization_id, client_id=client_id
        )
    except LinkGrantError as exc:
        raise _refused(exc) from exc
    app = await session.get(LinkApp, client_id)
    if client_secret is None or app is None:
        raise HTTPException(status_code=404, detail=f"No app {client_id}.")
    return _registered_app_body(app, client_secret)
