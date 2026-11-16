"""Dari Link for the signed-in user: consent, plans, connected apps, and apps.

The routing gateway validates an app's authorization request and sends the
user to the Dari app's consent page, which reads and approves the request
here. The user is whoever is signed in to the Dari app: the user's routes (consent,
keys, plans, grants) refuse an API key. Plans, keys, and grants are the
user's own, so a grant is made in the user's personal organization whatever
``{organization_id}`` names. Apps belong to the organization that registered
them; its owners and admins manage them, signed in or with an organization
key.
"""

from __future__ import annotations

from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.application.credentials import OrganizationCredentialService
from agent_host.application.errors import (
    OrganizationAccessError,
    OrganizationNotFoundError,
)
from agent_host.application.link import (
    LINK_API_KEY,
    LINK_PLAN_ONLY_CLIENT,
    LINK_SUBSCRIPTION_KINDS,
    LinkGrantError,
    LinkUsageTotals,
    approve_link_grant,
    disable_link_app,
    link_grant_usage_totals,
    link_key_providers,
    link_plan_kind,
    link_plan_title,
    link_plan_usable,
    link_plan_wanted,
    list_link_apps,
    list_link_grants,
    register_link_app,
    remove_link_plan,
    revoke_link_grant,
    rotate_link_app_secret,
    link_grant_budget_standings,
    set_link_grant_budget,
    set_link_grant_history,
    user_link_grant,
    user_link_plans,
)
from agent_host.application.organizations import OrganizationService
from agent_host.application.routing_model_catalog import provider_label
from agent_host.contracts.link_api import (
    LinkAppDisableResponseBody,
    LinkAppRegisterPublicPayload,
    LinkCodeResponseBody,
    LinkConnectedAppBody,
    LinkConnectedAppsResponseBody,
    LinkConsentAppBody,
    LinkConsentApprovePayload,
    LinkConsentGrantBody,
    LinkConsentPlanBody,
    LinkConsentResponseBody,
    LinkGrantBudgetPublicPayload,
    LinkGrantHistoryPayload,
    LinkGrantPlanBody,
    LinkGrantRevokeResponseBody,
    LinkGrantUpdateResponseBody,
    LinkKeyAddPayload,
    LinkKeyProviderBody,
    LinkPlanRemoveResponseBody,
    LinkRegisteredAppBody,
    LinkRegisteredAppsResponseBody,
    LinkUsageTotalsBody,
)
from agent_host.db import LinkApp, Organization, OrganizationCredential
from agent_host.domain import OrganizationRole
from app.dependencies import (
    OrganizationRouteAuthContext,
    get_db_session,
    get_organization_credential_service,
    get_organization_route_auth_context,
    get_organization_service,
)
from app.routes.internal.link import (
    app_body,
    budget_entries,
    budget_standings_body,
    subscription_body,
)

router = APIRouter(prefix="/organizations/{organization_id}/link", tags=["link"])


def _signed_in(
    organization_id: str,
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
) -> OrganizationRouteAuthContext:
    """The signed-in user; an API key (the ``current`` shortcut) is refused."""
    if organization_id == "current":
        raise HTTPException(
            status_code=403,
            detail="Dari Link is managed signed in to the Dari app, not with an API key.",
        )
    return org


async def _personal_organization_id(session: AsyncSession, user_id: str) -> str:
    """The user's personal organization, where their plans and grants live."""
    organization_id = await session.scalar(
        select(Organization.id).where(
            Organization.personal_owner_user_id == user_id,
            Organization.deleted_at.is_(None),
        )
    )
    if organization_id is None:
        raise HTTPException(
            status_code=404, detail="You have no personal organization."
        )
    return organization_id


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
    return HTTPException(
        status_code=403 if exc.code == "permission_denied" else 400, detail=str(exc)
    )


def _registered_app_body(
    app: LinkApp, client_secret: str | None = None
) -> LinkRegisteredAppBody:
    return LinkRegisteredAppBody(
        **app_body(app).model_dump(),
        created_at=app.created_at,
        disabled_at=app.disabled_at,
        client_secret=client_secret,
    )


def _plan_body(
    record: OrganizationCredential, clients: list[str]
) -> LinkConsentPlanBody:
    return LinkConsentPlanBody(
        **subscription_body(record).model_dump(),
        serves=LINK_PLAN_ONLY_CLIENT.get(record.oauth_provider or "", "any_app"),
        usable=link_plan_usable(record.oauth_provider, clients),
    )


def _usage_body(totals: LinkUsageTotals | None) -> LinkUsageTotalsBody:
    totals = totals or LinkUsageTotals()
    return LinkUsageTotalsBody(
        requests=totals.requests,
        errors=totals.errors,
        input_tokens=totals.input_tokens,
        output_tokens=totals.output_tokens,
        cache_read_tokens=totals.cache_read_tokens,
        cache_write_tokens=totals.cache_write_tokens,
    )


def _list(value: str | None) -> list[str]:
    """A space- or comma-separated list parameter."""
    return list(dict.fromkeys((value or "").replace(",", " ").split()))


@router.get("/consent", response_model=LinkConsentResponseBody)
async def consent(
    client_id: str = Query(min_length=1, max_length=255),
    redirect_uri: str = Query(min_length=1, max_length=2048),
    client: str | None = Query(default=None, max_length=512),
    plans: str | None = Query(default=None, max_length=512),
    key_providers: str | None = Query(default=None, max_length=512),
    grant_id: str | None = Query(default=None, min_length=1, max_length=64),
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(_signed_in),
) -> LinkConsentResponseBody:
    """The app asking, and the signed-in user's plans it asked to connect.

    ``client`` lists the clients the app runs, ``plans`` the plan kinds it
    wants, and ``key_providers`` whose API keys, as on the authorization
    request. ``grant_id`` (update mode) names the user's grant for the app
    that the request changes.
    """
    await _personal_organization_id(session, org.user_id)
    app = await session.get(LinkApp, client_id)
    if (
        app is None
        or app.disabled_at is not None
        or redirect_uri not in app.redirect_uris
    ):
        raise HTTPException(
            status_code=404,
            detail="This link request names an app or redirect URI Dari does not know.",
        )
    grant = None
    if grant_id is not None:
        grant = await user_link_grant(
            session, user_id=org.user_id, grant_id=grant_id, client_id=app.id
        )
        if grant is None:
            raise HTTPException(
                status_code=404,
                detail=f"You have no connection to {app.name} by that id.",
            )
    clients, kinds, providers = _list(client), _list(plans), _list(key_providers)
    return LinkConsentResponseBody(
        app=LinkConsentAppBody(
            client_id=app.id,
            name=app.name,
            redirect_host=urlsplit(redirect_uri).netloc,
        ),
        grant=None
        if grant is None
        else LinkConsentGrantBody(
            id=grant.id,
            credential_ids=list(grant.credential_ids),
            budget=budget_entries(grant.budget),
            save_history=grant.save_history,
        ),
        plans=[
            _plan_body(record, clients)
            for record in await user_link_plans(session, user_id=org.user_id)
            if link_plan_wanted(record, plans=kinds, key_providers=providers)
        ],
        connectable=[
            kind
            for kind in LINK_SUBSCRIPTION_KINDS
            if (not kinds or kind in kinds) and link_plan_usable(kind, clients)
        ],
        key_providers=[
            LinkKeyProviderBody(id=provider, name=provider_label(provider))
            for provider in link_key_providers()
            if (not kinds or LINK_API_KEY in kinds)
            and (not providers or provider in providers)
        ],
    )


@router.post("/consent", response_model=LinkCodeResponseBody)
async def approve(
    payload: LinkConsentApprovePayload,
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(_signed_in),
) -> LinkCodeResponseBody:
    """Create the grant on the chosen plans and return its one-time code."""
    try:
        code = await approve_link_grant(
            session,
            user_id=org.user_id,
            organization_id=await _personal_organization_id(session, org.user_id),
            client_id=payload.client_id,
            redirect_uri=payload.redirect_uri,
            code_challenge=payload.code_challenge,
            credential_ids=payload.credential_ids,
            budget=[
                (entry.window_minutes, entry.max_tokens) for entry in payload.budget
            ],
            clients=payload.clients,
            plans=payload.plans,
            key_providers=payload.key_providers,
            grant_id=payload.grant_id,
            save_history=payload.save_history,
        )
    except LinkGrantError as exc:
        raise _refused(exc) from exc
    return LinkCodeResponseBody(code=code)


@router.post(
    "/keys", response_model=LinkConsentPlanBody, status_code=status.HTTP_201_CREATED
)
async def add_key(
    payload: LinkKeyAddPayload,
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(_signed_in),
    credentials: OrganizationCredentialService = Depends(
        get_organization_credential_service
    ),
) -> LinkConsentPlanBody:
    """Save one of the user's own provider API keys, once the provider accepts it."""
    if payload.provider not in link_key_providers():
        raise HTTPException(
            status_code=400,
            detail=f"Dari Link takes no API keys for {payload.provider}.",
        )
    try:
        record = await credentials.add_user_api_key(
            session,
            user_id=org.user_id,
            provider=payload.provider,
            api_key=payload.api_key,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _plan_body(record, [])


@router.delete("/plans/{credential_id}", response_model=LinkPlanRemoveResponseBody)
async def remove_plan(
    credential_id: str,
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(_signed_in),
) -> LinkPlanRemoveResponseBody:
    """Forget one of the user's plans or API keys; a grant left empty is revoked."""
    if not await remove_link_plan(
        session, user_id=org.user_id, credential_id=credential_id
    ):
        raise HTTPException(status_code=404, detail=f"No plan {credential_id}.")
    return LinkPlanRemoveResponseBody(id=credential_id, removed=True)


@router.get("/grants", response_model=LinkConnectedAppsResponseBody)
async def list_grants(
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(_signed_in),
) -> LinkConnectedAppsResponseBody:
    """The apps the signed-in user connected, with what each shares and used."""
    grants = await list_link_grants(session, user_id=org.user_id)
    usage = await link_grant_usage_totals(session, [grant.id for grant, _ in grants])
    plans = {
        record.id: LinkGrantPlanBody(
            id=record.id,
            kind=link_plan_kind(record),
            title=link_plan_title(record),
            provider=record.oauth_provider or record.provider or "",
            label=record.label,
            account_email=record.safe_metadata.get("account_email"),
        )
        for record in await user_link_plans(session, user_id=org.user_id)
    }
    return LinkConnectedAppsResponseBody(
        grants=[
            LinkConnectedAppBody(
                id=grant.id,
                client_id=app.id,
                app_name=app.name,
                credential_ids=list(grant.credential_ids),
                created_at=grant.created_at,
                budget=budget_standings_body(
                    await link_grant_budget_standings(session, grant)
                ),
                save_history=grant.save_history,
                # A plan disconnected since the grant is no longer shared.
                plans=[plans[i] for i in grant.credential_ids if i in plans],
                usage=_usage_body(usage.get(grant.id)),
            )
            for grant, app in grants
        ]
    )


@router.delete("/grants/{grant_id}", response_model=LinkGrantRevokeResponseBody)
async def revoke_grant(
    grant_id: str,
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(_signed_in),
) -> LinkGrantRevokeResponseBody:
    """Disconnect an app: revoke the grant and every token of it."""
    if not await revoke_link_grant(session, user_id=org.user_id, grant_id=grant_id):
        raise HTTPException(status_code=404, detail=f"No grant {grant_id}.")
    return LinkGrantRevokeResponseBody(revoked=True)


@router.put("/grants/{grant_id}/budget", response_model=LinkGrantUpdateResponseBody)
async def set_grant_budget(
    grant_id: str,
    payload: LinkGrantBudgetPublicPayload,
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(_signed_in),
) -> LinkGrantUpdateResponseBody:
    """Replace a grant's budget; an empty list removes it."""
    try:
        updated = await set_link_grant_budget(
            session,
            user_id=org.user_id,
            grant_id=grant_id,
            budget=[
                (entry.window_minutes, entry.max_tokens) for entry in payload.budget
            ],
        )
    except LinkGrantError as exc:
        raise _refused(exc) from exc
    if not updated:
        raise HTTPException(status_code=404, detail=f"No grant {grant_id}.")
    return LinkGrantUpdateResponseBody(updated=True)


@router.put("/grants/{grant_id}/history", response_model=LinkGrantUpdateResponseBody)
async def set_grant_history(
    grant_id: str,
    payload: LinkGrantHistoryPayload,
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(_signed_in),
) -> LinkGrantUpdateResponseBody:
    """Choose whether a grant's requests keep their content."""
    if not await set_link_grant_history(
        session,
        user_id=org.user_id,
        grant_id=grant_id,
        save_history=payload.save_history,
    ):
        raise HTTPException(status_code=404, detail=f"No grant {grant_id}.")
    return LinkGrantUpdateResponseBody(updated=True)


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
