"""Dari Link apps: the organization's owners and admins register and manage
them, see the connections users made to them, and pay for those users,
signed in or with an organization key. A signed-in user also gets the ticket
that signs the Link pages in as them.

Everything else in Link (consent, plans, a user's own connections) is the
routing service's, which stores it in Postgres directly.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.application.errors import (
    OrganizationAccessError,
    OrganizationNotFoundError,
)
from agent_host.application.link import (
    LinkConnection,
    LinkGrantError,
    LinkUsageCount,
    LinkUsageSummary,
    RoutingLinkApps,
    count_link_connections,
    disable_link_app,
    get_link_app,
    get_link_connection,
    link_usage_summary,
    link_plan_kind,
    link_plan_provider,
    list_link_apps,
    list_link_connections,
    register_link_app,
    rotate_link_app_secret,
    update_link_app,
)
from agent_host.application.billing import BillingService
from agent_host.application.link_billing import (
    link_billing_state,
    set_link_cancel_at_period_end,
    start_link_checkout,
)
from agent_host.application.organizations import OrganizationService
from agent_host.application.subscription_oauth import (
    OrganizationCredentialOAuthService,
)
from agent_host.contracts.link_api import (
    LinkAppBody,
    LinkAppDisableResponseBody,
    LinkAppRegisterPublicPayload,
    LinkAppUpdatePayload,
    LinkAppUsageBody,
    LinkBillingBody,
    LinkBillingCheckoutBody,
    LinkBillingCheckoutPayload,
    LinkBillingMonthBody,
    LinkBillingSubscriptionBody,
    LinkBudgetWindowBody,
    LinkConnectionBody,
    LinkConnectionDetailBody,
    LinkConnectionPlanBody,
    LinkConnectionPlanUsageBody,
    LinkConnectionsResponseBody,
    LinkRegisteredAppBody,
    LinkRegisteredAppsResponseBody,
    LinkSignInTicketBody,
    LinkSignInTicketPayload,
    LinkUsageBody,
    LinkUsageCountBody,
    LinkUsageDayBody,
    LinkUsageModelBody,
)
from agent_host.contracts.helpers.datetimes import normalize_utc
from agent_host.db import LinkApp, OrganizationCredential
from agent_host.domain import OrganizationRole
from agent_host.observability import capture_async
from app.dependencies import (
    OrganizationRouteAuthContext,
    get_billing_service,
    get_current_user_id,
    get_db_session,
    get_link_apps,
    get_organization_credential_oauth_service,
    get_organization_route_auth_context,
    get_organization_service,
)

router = APIRouter(prefix="/organizations/{organization_id}/link", tags=["link"])
sign_in_router = APIRouter(prefix="/link", tags=["link"])


def app_body(app: LinkApp) -> LinkAppBody:
    return LinkAppBody(
        client_id=app.id,
        name=app.name,
        redirect_uris=list(app.redirect_uris),
        confidential=app.client_secret_hash is not None,
    )


@sign_in_router.post("/sign-in", response_model=LinkSignInTicketBody)
async def sign_in(
    payload: LinkSignInTicketPayload,
    user_id: str = Depends(get_current_user_id),
    oauth: OrganizationCredentialOAuthService = Depends(
        get_organization_credential_oauth_service
    ),
) -> LinkSignInTicketBody:
    """The ticket that signs the Link pages in as this user, for the state
    those pages hold in the browser."""
    return LinkSignInTicketBody(
        ticket=await oauth.link_sign_in_ticket(user_id=user_id, state=payload.state)
    )


def _limit_value(limit: dict[str, Any] | None, key: str) -> float | None:
    value = None if limit is None else limit.get(key)
    return None if value is None else float(value)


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
    apps: RoutingLinkApps = Depends(get_link_apps),
) -> LinkRegisteredAppBody:
    """Register an app; a confidential one's client secret is returned once."""
    await _require_admin(session, organizations, org)
    try:
        app, client_secret = await register_link_app(
            session,
            apps=apps,
            organization_id=org.organization_id,
            user_id=org.user_id,
            name=payload.name,
            redirect_uris=payload.redirect_uris,
            confidential=payload.confidential,
        )
    except LinkGrantError as exc:
        raise _refused(exc) from exc
    await capture_async(
        "link.app_registered",
        distinct_id=org.user_id,
        properties={
            "link_app_id": app.id,
            "app_name": app.name,
            "confidential": client_secret is not None,
            "via": "console",
        },
        organization_id=org.organization_id,
    )
    return _registered_app_body(app, client_secret)


@router.patch("/apps/{client_id}", response_model=LinkRegisteredAppBody)
async def update_app(
    client_id: str,
    payload: LinkAppUpdatePayload,
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    organizations: OrganizationService = Depends(get_organization_service),
    apps: RoutingLinkApps = Depends(get_link_apps),
) -> LinkRegisteredAppBody:
    """Rename an app or change its redirect URIs; a new connection may return
    only to the new ones."""
    await _require_admin(session, organizations, org)
    try:
        app = await update_link_app(
            session,
            apps=apps,
            organization_id=org.organization_id,
            client_id=client_id,
            name=payload.name,
            redirect_uris=payload.redirect_uris,
        )
    except LinkGrantError as exc:
        raise _refused(exc) from exc
    if app is None:
        raise HTTPException(status_code=404, detail=f"No app {client_id}.")
    return _registered_app_body(app)


@router.delete("/apps/{client_id}", response_model=LinkAppDisableResponseBody)
async def disable_app(
    client_id: str,
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    organizations: OrganizationService = Depends(get_organization_service),
) -> LinkAppDisableResponseBody:
    """Disable an app: it is refused consent and tokens, and its grants end."""
    await _require_admin(session, organizations, org)
    ended = await disable_link_app(
        session, organization_id=org.organization_id, client_id=client_id
    )
    if ended is None:
        raise HTTPException(status_code=404, detail=f"No app {client_id}.")
    await capture_async(
        "link.app_disabled",
        distinct_id=org.user_id,
        properties={"link_app_id": client_id, "grants_ended": len(ended)},
        organization_id=org.organization_id,
    )
    # As the gateway reports a connection its app ends.
    for grant in ended:
        await capture_async(
            "link.disconnected",
            distinct_id=grant.user_id,
            properties={
                "link_app_id": client_id,
                "grant_id": grant.id,
                "endpoint": False,
                "plan_count": len(grant.credential_ids),
                "by": "app",
            },
        )
    return LinkAppDisableResponseBody(client_id=client_id, disabled=True)


@router.post("/apps/{client_id}/secret", response_model=LinkRegisteredAppBody)
async def rotate_app_secret(
    client_id: str,
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    organizations: OrganizationService = Depends(get_organization_service),
    apps: RoutingLinkApps = Depends(get_link_apps),
) -> LinkRegisteredAppBody:
    """A new client secret for a confidential app, returned once; the old one stops."""
    await _require_admin(session, organizations, org)
    try:
        client_secret = await rotate_link_app_secret(
            session,
            apps=apps,
            organization_id=org.organization_id,
            client_id=client_id,
        )
    except LinkGrantError as exc:
        raise _refused(exc) from exc
    app = await session.get(LinkApp, client_id)
    if client_secret is None or app is None:
        raise HTTPException(status_code=404, detail=f"No app {client_id}.")
    return _registered_app_body(app, client_secret)


@router.get("/apps/{client_id}/usage", response_model=LinkAppUsageBody)
async def app_usage(
    client_id: str,
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    organizations: OrganizationService = Depends(get_organization_service),
) -> LinkAppUsageBody:
    """What one app's connections used over the last 30 days, and how many
    are live."""
    await _require_admin(session, organizations, org)
    if not await get_link_app(
        session, organization_id=org.organization_id, client_id=client_id
    ):
        raise HTTPException(status_code=404, detail=f"No app {client_id}.")
    return LinkAppUsageBody(
        **_usage_body(
            await link_usage_summary(session, client_id=client_id)
        ).model_dump(),
        connections=await count_link_connections(
            session, organization_id=org.organization_id, client_id=client_id
        ),
    )


# Enough for a page; `total` says when there are more.
_CONNECTIONS_LIMIT = 200


def _count_body(count: LinkUsageCount) -> LinkUsageCountBody:
    return LinkUsageCountBody(
        requests=count.requests,
        tokens=count.tokens,
        cost_usd=count.cost_usd,
        users=count.users,
    )


def _usage_body(summary: LinkUsageSummary) -> LinkUsageBody:
    return LinkUsageBody(
        since=summary.since,
        total=_count_body(summary.total),
        days=[
            LinkUsageDayBody(day=day, **_count_body(count).model_dump())
            for day, count in summary.days
        ],
        models=[
            LinkUsageModelBody(model=model, **_count_body(count).model_dump())
            for model, count in summary.models
        ],
    )


def _plan_body(plan: OrganizationCredential) -> LinkConnectionPlanBody:
    return LinkConnectionPlanBody(
        kind=link_plan_kind(plan),
        provider=link_plan_provider(plan),
        label=plan.label or plan.safe_metadata.get("account_email"),
    )


def _connection_body(connection: LinkConnection) -> LinkConnectionBody:
    return LinkConnectionBody(
        grant_id=connection.grant.id,
        client_id=connection.app.id,
        app_name=connection.app.name,
        connected_at=connection.grant.created_at,
        plans=[_plan_body(plan) for plan in connection.plans],
        requests=connection.requests,
        tokens=connection.tokens,
        last_used_at=connection.last_used_at,
    )


@router.get("/connections", response_model=LinkConnectionsResponseBody)
async def list_connections(
    client_id: str | None = None,
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    organizations: OrganizationService = Depends(get_organization_service),
) -> LinkConnectionsResponseBody:
    """The live connections users made to this organization's apps, or to the
    app ``client_id``, newest first: what each connected and has used. A user
    is named only by their connection, never by their Dari account."""
    await _require_admin(session, organizations, org)
    connections, totals = await list_link_connections(
        session,
        organization_id=org.organization_id,
        client_id=client_id,
        limit=_CONNECTIONS_LIMIT,
    )
    return LinkConnectionsResponseBody(
        connections=[_connection_body(connection) for connection in connections],
        total=totals.connections,
        requests=totals.requests,
        tokens=totals.tokens,
    )


@router.get("/connections/{grant_id}", response_model=LinkConnectionDetailBody)
async def get_connection(
    grant_id: str,
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    organizations: OrganizationService = Depends(get_organization_service),
) -> LinkConnectionDetailBody:
    """One live connection: what it shares, its limits, and what it used over
    the last 30 days, per day, model, and plan."""
    await _require_admin(session, organizations, org)
    connection = await get_link_connection(
        session, organization_id=org.organization_id, grant_id=grant_id
    )
    if connection is None:
        raise HTTPException(status_code=404, detail=f"No connection {grant_id}.")
    summary = await link_usage_summary(session, grant_id=grant_id)
    # A plan's limit is a share of its usage; an API key's is dollars a month.
    limits = {
        limit["credential_id"]: limit
        for limit in connection.grant.credential_limits or []
    }
    unused = LinkUsageCount(requests=0, tokens=0, cost_usd=0.0, users=0)
    return LinkConnectionDetailBody(
        **_connection_body(connection).model_dump(exclude={"plans"}),
        plans=[
            LinkConnectionPlanUsageBody(
                **_plan_body(plan).model_dump(),
                usage=_count_body(summary.plans.get(plan.id, unused)),
                limit_percent=_limit_value(limits.get(plan.id), "max_percent"),
                monthly_limit_usd=_limit_value(limits.get(plan.id), "monthly_usd"),
            )
            for plan in connection.plans
        ],
        budget=(
            None
            if connection.grant.budget is None
            else [LinkBudgetWindowBody(**window) for window in connection.grant.budget]
        ),
        usage=_usage_body(summary),
    )


async def _billing_body(session: AsyncSession, organization_id: str) -> LinkBillingBody:
    state = await link_billing_state(session, organization_id=organization_id)
    billing = state.billing
    return LinkBillingBody(
        price_per_user_usd=state.terms.price_per_user_usd,
        free_users=state.terms.free_users,
        subscription=(
            None
            if billing is None
            else LinkBillingSubscriptionBody(
                status=billing.status or "unknown",
                cancel_at_period_end=billing.cancel_at_period_end,
                current_period_start=normalize_utc(billing.current_period_start),
                current_period_end=normalize_utc(billing.current_period_end),
            )
        ),
        since=state.since,
        users=state.users,
        estimated_usd=state.estimated_usd,
        months=[
            LinkBillingMonthBody(month=month.month, users=month.users)
            for month in state.months
        ],
    )


@router.get("/billing", response_model=LinkBillingBody)
async def get_billing(
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    organizations: OrganizationService = Depends(get_organization_service),
) -> LinkBillingBody:
    """The organization's Link billing: its subscription, if any, and the
    users it is billed for so far this period."""
    await _require_admin(session, organizations, org)
    return await _billing_body(session, org.organization_id)


@router.post(
    "/billing/checkout",
    response_model=LinkBillingCheckoutBody,
    status_code=status.HTTP_201_CREATED,
)
async def start_billing_checkout(
    payload: LinkBillingCheckoutPayload,
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    organizations: OrganizationService = Depends(get_organization_service),
    billing: BillingService = Depends(get_billing_service),
) -> LinkBillingCheckoutBody:
    """A Stripe Checkout page that saves a card and starts Link billing."""
    await _require_admin(session, organizations, org)
    try:
        url = await start_link_checkout(
            session,
            stripe=billing.require_stripe(),
            organization_id=org.organization_id,
            success_url=str(payload.success_url),
            cancel_url=str(payload.cancel_url),
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    await capture_async(
        "link.billing_checkout_started",
        distinct_id=org.user_id,
        organization_id=org.organization_id,
    )
    return LinkBillingCheckoutBody(checkout_url=url)


async def _set_cancel_at_period_end(
    session: AsyncSession,
    org: OrganizationRouteAuthContext,
    organizations: OrganizationService,
    billing: BillingService,
    cancel_at_period_end: bool,
) -> LinkBillingBody:
    await _require_admin(session, organizations, org)
    try:
        await set_link_cancel_at_period_end(
            session,
            stripe=billing.require_stripe(),
            organization_id=org.organization_id,
            cancel_at_period_end=cancel_at_period_end,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return await _billing_body(session, org.organization_id)


@router.post("/billing/cancel", response_model=LinkBillingBody)
async def cancel_billing(
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    organizations: OrganizationService = Depends(get_organization_service),
    billing: BillingService = Depends(get_billing_service),
) -> LinkBillingBody:
    """End Link billing with the current period, which is still billed."""
    return await _set_cancel_at_period_end(session, org, organizations, billing, True)


@router.post("/billing/resume", response_model=LinkBillingBody)
async def resume_billing(
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    organizations: OrganizationService = Depends(get_organization_service),
    billing: BillingService = Depends(get_billing_service),
) -> LinkBillingBody:
    """Keep Link billing past the current period after all."""
    return await _set_cancel_at_period_end(session, org, organizations, billing, False)
