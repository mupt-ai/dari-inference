"""Internal Dari Link routes the routing gateway's hosted platform calls.

The gateway serves the OAuth protocol and validates its parameters; these
routes authenticate the user's personal management key and the app's client
secret, and store apps, grants, and token hashes. Users approve grants on the
Dari app, through the public routes in ``v1/organizations/link.py``. Refusals answer 400, 403,
or 404 with ``{"detail": {"code", "message"}}``; an unusable key answers 401,
and a dead link token 401 with a detail naming why.
"""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Header, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.application.link import (
    LinkGrantError,
    LinkTokenRejectedError,
    exchange_link_code,
    exchange_link_token,
    link_grant_budget_standings,
    link_grant_for_access_token,
    link_plan_kind,
    link_plan_title,
    link_usage,
    list_link_grants,
    refresh_link_grant,
    register_link_app,
    revoke_link_grant,
    revoke_link_token,
    set_link_grant_budget,
)
from agent_host.application.credentials import current_subscription_usage
from agent_host.application.link_budget import BudgetStanding
from agent_host.application.errors import (
    OrganizationAccessError,
    OrganizationNotFoundError,
)
from agent_host.application.organizations import (
    API_KEY_TYPE_MANAGEMENT,
    OrganizationService,
)
from agent_host.contracts.helpers.datetimes import normalize_utc
from agent_host.contracts.link_api import (
    LinkAccessTokenPayload,
    LinkApiKeyPayload,
    LinkAppBody,
    LinkAppLookupPayload,
    LinkAppLookupResponseBody,
    LinkAppRegisteredBody,
    LinkAppRegisterPayload,
    LinkBudgetEntry,
    LinkBudgetStandingBody,
    LinkGrantBudgetPayload,
    LinkGrantUpdateResponseBody,
    LinkChildTokenResponseBody,
    LinkCodeExchangePayload,
    LinkGrantBody,
    LinkGrantDetailBody,
    LinkGrantUserBody,
    LinkGrantLookupResponseBody,
    LinkGrantRevokePayload,
    LinkGrantRevokeResponseBody,
    LinkGrantsResponseBody,
    LinkRefreshPayload,
    LinkSubscriptionBody,
    LinkTokenExchangePayload,
    LinkTokenRevokePayload,
    LinkModelUsageBody,
    LinkTagUsageBody,
    LinkUsageBody,
    LinkUsageWindowBody,
    LinkUsageQueryPayload,
    LinkUsageResponseBody,
    LinkTokensResponseBody,
)
from agent_host.db import LinkApp, OrganizationCredential, User
from agent_host.domain import OrganizationRole
from app.dependencies import (
    get_app_settings,
    get_db_session,
    get_organization_service,
    require_internal_token,
)
from app.settings import Settings

router = APIRouter(prefix="/internal/link", tags=["internal-link"])


async def _user_key(
    session: AsyncSession, organizations: OrganizationService, api_key: str
) -> tuple[str, str]:
    """The organization and user of a personal management key."""
    auth = await organizations.authenticate_api_key(
        session, plaintext_key=api_key, required_key_type=API_KEY_TYPE_MANAGEMENT
    )
    if auth is None:
        raise HTTPException(status_code=401, detail="Invalid Dari API key.")
    # Grants use one person's subscriptions, so only a key that is theirs acts.
    if auth.credential_user_id is None:
        raise HTTPException(
            status_code=403,
            detail={
                "code": "permission_denied",
                "message": "Use your personal Dari key, such as the one `dari login` saves.",
            },
        )
    return auth.organization_id, auth.credential_user_id


async def _developer_key(
    session: AsyncSession, organizations: OrganizationService, api_key: str
) -> tuple[str, str]:
    """The organization of any management key, and who stands behind it.

    An app belongs to the organization that registers it, so a developer may
    use an organization key that is no one's personal key. Its user must be an
    owner or admin, as on the dashboard.
    """
    auth = await organizations.authenticate_api_key(
        session, plaintext_key=api_key, required_key_type=API_KEY_TYPE_MANAGEMENT
    )
    if auth is None:
        raise HTTPException(status_code=401, detail="Invalid Dari API key.")
    try:
        membership = await organizations.require_membership(
            session,
            organization_id=auth.organization_id,
            user_id=auth.effective_user_id,
        )
    except (OrganizationNotFoundError, OrganizationAccessError):
        membership = None
    if membership is None or membership.role not in {
        OrganizationRole.OWNER,
        OrganizationRole.ADMIN,
    }:
        raise HTTPException(
            status_code=403,
            detail={
                "code": "permission_denied",
                "message": "Only organization owners and admins register Dari Link apps.",
            },
        )
    return auth.organization_id, auth.effective_user_id


def refused(exc: LinkGrantError) -> HTTPException:
    return HTTPException(
        status_code=403 if exc.code == "permission_denied" else 400,
        detail={"code": exc.code, "message": str(exc)},
    )


def link_token_rejected_detail(exc: LinkTokenRejectedError) -> dict[str, str]:
    """The 401 detail for a dead link token: why, and who revoked its grant."""
    return {
        "code": exc.code,
        "message": str(exc),
        **({} if exc.revoked_by is None else {"revoked_by": exc.revoked_by}),
        **(
            {} if exc.revoked_at is None else {"revoked_at": exc.revoked_at.isoformat()}
        ),
    }


def subscription_body(
    record: OrganizationCredential, budget: list[BudgetStanding] | None = None
) -> LinkSubscriptionBody:
    until = record.unavailable_until
    usage = current_subscription_usage(record)
    return LinkSubscriptionBody(
        id=record.id,
        kind=link_plan_kind(record),
        title=link_plan_title(record),
        provider=record.oauth_provider or record.provider or "",
        name=record.name,
        label=record.label,
        account_email=record.safe_metadata.get("account_email"),
        unavailable_until=(
            None
            if until is None or normalize_utc(until) <= datetime.now(tz=UTC)
            else until
        ),
        # The windows the plan last reported that have not reset.
        usage=[
            LinkUsageWindowBody(
                minutes=window.minutes,
                utilization=window.utilization,
                resets_at=window.resets_at,
            )
            for window in (usage.windows if usage is not None else ())
        ],
        budget=[
            LinkBudgetStandingBody(
                window_minutes=standing.window_minutes,
                max_share=standing.max_share,
                used_share=round(standing.used_share, 4),
                resets_at=standing.resets_at,
            )
            for standing in budget or []
        ],
    )


def budget_entries(value: list[dict[str, float]] | None) -> list[LinkBudgetEntry]:
    return [
        LinkBudgetEntry(
            window_minutes=int(entry["window_minutes"]), max_share=entry["max_share"]
        )
        for entry in value or []
    ]


def app_body(app: LinkApp) -> LinkAppBody:
    return LinkAppBody(
        client_id=app.id,
        name=app.name,
        redirect_uris=list(app.redirect_uris),
        confidential=app.client_secret_hash is not None,
    )


@router.post("/apps", response_model=LinkAppRegisteredBody, status_code=201)
async def register_app(
    payload: LinkAppRegisterPayload,
    internal_token: str | None = Header(default=None, alias="X-Dari-Internal-Token"),
    settings: Settings = Depends(get_app_settings),
    session: AsyncSession = Depends(get_db_session),
    organizations: OrganizationService = Depends(get_organization_service),
) -> LinkAppRegisteredBody:
    require_internal_token(settings, internal_token)
    # Without a key, an open registration (RFC 7591) that no one owns.
    organization_id, user_id = (
        (None, None)
        if payload.api_key is None
        else await _developer_key(session, organizations, payload.api_key)
    )
    try:
        app, client_secret = await register_link_app(
            session,
            organization_id=organization_id,
            user_id=user_id,
            name=payload.name,
            redirect_uris=payload.redirect_uris,
            confidential=payload.confidential,
        )
    except LinkGrantError as exc:
        raise refused(exc) from exc
    return LinkAppRegisteredBody(
        **app_body(app).model_dump(), client_secret=client_secret
    )


@router.post("/apps/lookup", response_model=LinkAppLookupResponseBody)
async def lookup_app(
    payload: LinkAppLookupPayload,
    internal_token: str | None = Header(default=None, alias="X-Dari-Internal-Token"),
    settings: Settings = Depends(get_app_settings),
    session: AsyncSession = Depends(get_db_session),
) -> LinkAppLookupResponseBody:
    require_internal_token(settings, internal_token)
    app = await session.get(LinkApp, payload.client_id)
    # A disabled app is unknown to the authorization endpoint.
    return LinkAppLookupResponseBody(
        app=None if app is None or app.disabled_at is not None else app_body(app)
    )


@router.post("/token/code", response_model=LinkTokensResponseBody)
async def exchange_code(
    payload: LinkCodeExchangePayload,
    internal_token: str | None = Header(default=None, alias="X-Dari-Internal-Token"),
    settings: Settings = Depends(get_app_settings),
    session: AsyncSession = Depends(get_db_session),
) -> LinkTokensResponseBody:
    require_internal_token(settings, internal_token)
    try:
        tokens = await exchange_link_code(
            session,
            client_id=payload.client_id,
            client_secret=payload.client_secret,
            code=payload.code,
            redirect_uri=payload.redirect_uri,
            code_challenge=payload.code_challenge,
        )
    except LinkGrantError as exc:
        raise refused(exc) from exc
    return LinkTokensResponseBody(
        access_token=tokens.access_token,
        refresh_token=tokens.refresh_token,
        expires_in=tokens.expires_in,
    )


@router.post("/token/refresh", response_model=LinkTokensResponseBody)
async def refresh(
    payload: LinkRefreshPayload,
    internal_token: str | None = Header(default=None, alias="X-Dari-Internal-Token"),
    settings: Settings = Depends(get_app_settings),
    session: AsyncSession = Depends(get_db_session),
) -> LinkTokensResponseBody:
    require_internal_token(settings, internal_token)
    try:
        tokens = await refresh_link_grant(
            session,
            client_id=payload.client_id,
            client_secret=payload.client_secret,
            refresh_token=payload.refresh_token,
        )
    except LinkGrantError as exc:
        raise refused(exc) from exc
    return LinkTokensResponseBody(
        access_token=tokens.access_token,
        refresh_token=tokens.refresh_token,
        expires_in=tokens.expires_in,
    )


@router.post("/token/exchange", response_model=LinkChildTokenResponseBody)
async def exchange_token(
    payload: LinkTokenExchangePayload,
    internal_token: str | None = Header(default=None, alias="X-Dari-Internal-Token"),
    settings: Settings = Depends(get_app_settings),
    session: AsyncSession = Depends(get_db_session),
) -> LinkChildTokenResponseBody:
    """Mint a one-model child token from the grant's access token."""
    require_internal_token(settings, internal_token)
    try:
        child = await exchange_link_token(
            session,
            client_id=payload.client_id,
            client_secret=payload.client_secret,
            subject_token=payload.subject_token,
            models=[(entry.model, entry.thinking) for entry in payload.models],
            expires_in=payload.expires_in,
            tags=payload.tags,
        )
    except LinkGrantError as exc:
        raise refused(exc) from exc
    return LinkChildTokenResponseBody(
        access_token=child.access_token,
        expires_in=child.expires_in,
        grant_id=child.grant_id,
    )


@router.post("/usage", response_model=LinkUsageResponseBody)
async def grant_usage(
    payload: LinkUsageQueryPayload,
    internal_token: str | None = Header(default=None, alias="X-Dari-Internal-Token"),
    settings: Settings = Depends(get_app_settings),
    session: AsyncSession = Depends(get_db_session),
) -> LinkUsageResponseBody:
    """What the grant an access token belongs to used, by tags and time."""
    require_internal_token(settings, internal_token)
    try:
        summary = await link_usage(
            session,
            payload.access_token,
            tags=payload.tags,
            since=None if payload.since is None else normalize_utc(payload.since),
            until=None if payload.until is None else normalize_utc(payload.until),
            group_by_tag=payload.group_by_tag,
            request_id=payload.request_id,
        )
    except LinkTokenRejectedError as exc:
        raise HTTPException(
            status_code=401, detail=link_token_rejected_detail(exc)
        ) from exc
    except LinkGrantError as exc:
        raise refused(exc) from exc
    if summary is None:
        return LinkUsageResponseBody(usage=None)
    totals = summary.totals
    return LinkUsageResponseBody(
        usage=LinkUsageBody(
            requests=totals.requests,
            errors=totals.errors,
            input_tokens=totals.input_tokens,
            output_tokens=totals.output_tokens,
            cache_read_tokens=totals.cache_read_tokens,
            cache_write_tokens=totals.cache_write_tokens,
            by_model=[
                LinkModelUsageBody(
                    model=entry.model,
                    thinking=entry.thinking,
                    requests=entry.requests,
                    errors=entry.errors,
                    input_tokens=entry.input_tokens,
                    output_tokens=entry.output_tokens,
                    cache_read_tokens=entry.cache_read_tokens,
                    cache_write_tokens=entry.cache_write_tokens,
                )
                for entry in summary.by_model
            ],
            by_tag=(
                None
                if summary.by_tag is None
                else [
                    LinkTagUsageBody(
                        value=entry.value,
                        requests=entry.requests,
                        errors=entry.errors,
                        input_tokens=entry.input_tokens,
                        output_tokens=entry.output_tokens,
                        cache_read_tokens=entry.cache_read_tokens,
                        cache_write_tokens=entry.cache_write_tokens,
                    )
                    for entry in summary.by_tag
                ]
            ),
        )
    )


@router.post("/grant", response_model=LinkGrantLookupResponseBody)
async def lookup_grant(
    payload: LinkAccessTokenPayload,
    internal_token: str | None = Header(default=None, alias="X-Dari-Internal-Token"),
    settings: Settings = Depends(get_app_settings),
    session: AsyncSession = Depends(get_db_session),
) -> LinkGrantLookupResponseBody:
    """The live grant an access token belongs to, as its app sees it."""
    require_internal_token(settings, internal_token)
    try:
        found = await link_grant_for_access_token(session, payload.access_token)
    except LinkTokenRejectedError as exc:
        raise HTTPException(
            status_code=401, detail=link_token_rejected_detail(exc)
        ) from exc
    except LinkGrantError as exc:
        raise refused(exc) from exc
    if found is None:
        return LinkGrantLookupResponseBody(grant=None)
    grant, app, plans = found
    standings = await link_grant_budget_standings(session, grant)
    user = await session.get(User, grant.user_id)
    return LinkGrantLookupResponseBody(
        grant=LinkGrantDetailBody(
            id=grant.id,
            client_id=app.id,
            app_name=app.name,
            created_at=grant.created_at,
            subscriptions=[
                subscription_body(record, standings.get(record.id)) for record in plans
            ],
            budget=budget_entries(grant.budget),
            user=None
            if user is None
            else LinkGrantUserBody(email=user.email, name=user.display_name),
        )
    )


@router.post("/revoke", response_model=LinkGrantRevokeResponseBody)
async def revoke_token(
    payload: LinkTokenRevokePayload,
    internal_token: str | None = Header(default=None, alias="X-Dari-Internal-Token"),
    settings: Settings = Depends(get_app_settings),
    session: AsyncSession = Depends(get_db_session),
) -> LinkGrantRevokeResponseBody:
    """The app revokes the grant one of its tokens belongs to (RFC 7009)."""
    require_internal_token(settings, internal_token)
    try:
        revoked = await revoke_link_token(
            session,
            client_id=payload.client_id,
            client_secret=payload.client_secret,
            token=payload.token,
        )
    except LinkGrantError as exc:
        raise refused(exc) from exc
    return LinkGrantRevokeResponseBody(revoked=revoked)


@router.post("/grants", response_model=LinkGrantsResponseBody)
async def list_grants(
    payload: LinkApiKeyPayload,
    internal_token: str | None = Header(default=None, alias="X-Dari-Internal-Token"),
    settings: Settings = Depends(get_app_settings),
    session: AsyncSession = Depends(get_db_session),
    organizations: OrganizationService = Depends(get_organization_service),
) -> LinkGrantsResponseBody:
    require_internal_token(settings, internal_token)
    _, user_id = await _user_key(session, organizations, payload.api_key)
    return LinkGrantsResponseBody(
        grants=[
            LinkGrantBody(
                id=grant.id,
                client_id=app.id,
                app_name=app.name,
                credential_ids=list(grant.credential_ids),
                created_at=grant.created_at,
                budget=budget_entries(grant.budget),
                save_history=grant.save_history,
            )
            for grant, app in await list_link_grants(session, user_id=user_id)
        ]
    )


@router.post("/grants/revoke", response_model=LinkGrantRevokeResponseBody)
async def revoke_grant(
    payload: LinkGrantRevokePayload,
    internal_token: str | None = Header(default=None, alias="X-Dari-Internal-Token"),
    settings: Settings = Depends(get_app_settings),
    session: AsyncSession = Depends(get_db_session),
    organizations: OrganizationService = Depends(get_organization_service),
) -> LinkGrantRevokeResponseBody:
    require_internal_token(settings, internal_token)
    _, user_id = await _user_key(session, organizations, payload.api_key)
    revoked = await revoke_link_grant(
        session, user_id=user_id, grant_id=payload.grant_id
    )
    return LinkGrantRevokeResponseBody(revoked=revoked)


@router.post("/grants/budget", response_model=LinkGrantUpdateResponseBody)
async def set_grant_budget(
    payload: LinkGrantBudgetPayload,
    internal_token: str | None = Header(default=None, alias="X-Dari-Internal-Token"),
    settings: Settings = Depends(get_app_settings),
    session: AsyncSession = Depends(get_db_session),
    organizations: OrganizationService = Depends(get_organization_service),
) -> LinkGrantUpdateResponseBody:
    """Replace one of the user's grants' budget; false when it has none by that id."""
    require_internal_token(settings, internal_token)
    _, user_id = await _user_key(session, organizations, payload.api_key)
    try:
        updated = await set_link_grant_budget(
            session,
            user_id=user_id,
            grant_id=payload.grant_id,
            budget=[
                (entry.window_minutes, entry.max_share) for entry in payload.budget
            ],
        )
    except LinkGrantError as exc:
        raise refused(exc) from exc
    return LinkGrantUpdateResponseBody(updated=updated)
