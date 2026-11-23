"""Internal Dari Link routes: the storage the routing gateway's Link runs on.

Every Link rule is the gateway's (``dari/packages/gateway/src/link/``); the
hosted platform calls these with the internal token, and each one stores or
reads rows in one atomic step and decides nothing. Two also authenticate a
Dari key for the gateway (``/apps`` and ``/manager``), two run a provider
check or flow on its behalf (``/keys`` and ``/connect``), and one opens a
sign-in ticket the Dari app sealed (``/sign-in/redeem``). Times are epoch
milliseconds. Refusals answer 400, 403, or 404 with
``{"detail": {"code", "message"}}``; an unusable key answers 401.
"""

from __future__ import annotations

import math
from datetime import UTC, datetime

import jwt
from fastapi import APIRouter, Depends, Header, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.application.credentials import (
    OrganizationCredentialService,
    current_subscription_usage,
)
from agent_host.application.errors import (
    OrganizationAccessError,
    OrganizationNotFoundError,
)
from agent_host.application.link import (
    LinkTokenIssue,
    create_link_endpoint,
    delete_link_token,
    end_link_grant,
    issue_link_tokens,
    link_app_record,
    link_grant_budget_uses,
    link_plan_kind,
    link_plan_provider,
    link_plans_by_id,
    link_token_record,
    link_usage_records,
    list_link_grants,
    live_link_grant,
    parse_link_budget,
    parse_link_limits,
    personal_organization_id,
    redeem_link_code,
    remove_link_plan,
    save_link_grant,
    store_link_app,
    update_link_grant,
    user_link_plans,
)
from agent_host.application.organizations import (
    API_KEY_TYPE_MANAGEMENT,
    OrganizationService,
)
from agent_host.application.subscription_oauth import (
    OrganizationCredentialOAuthService,
)
from agent_host.contracts.credentials import SubscriptionUsage
from agent_host.contracts.helpers.datetimes import normalize_utc
from agent_host.contracts.link_api import (
    LinkApiKeyPayload,
    LinkAppBody,
    LinkAppLookupPayload,
    LinkAppRecordBody,
    LinkAppRecordResponseBody,
    LinkAppRegisterPayload,
    LinkBudgetEntry,
    LinkBudgetUseBody,
    LinkBudgetUsesPayload,
    LinkBudgetUsesResponseBody,
    LinkCodeRedeemPayload,
    LinkCodeRedeemResponseBody,
    LinkConnectCompletePayload,
    LinkConnectStartPayload,
    LinkConnectStartResponseBody,
    LinkEndpointCreatePayload,
    LinkGrantBody,
    LinkGrantEndPayload,
    LinkGrantIdPayload,
    LinkGrantResponseBody,
    LinkGrantRevokeResponseBody,
    LinkGrantSavePayload,
    LinkGrantSaveResponseBody,
    LinkGrantsListPayload,
    LinkGrantsResponseBody,
    LinkGrantUpdatePayload,
    LinkGrantUpdateResponseBody,
    LinkKeyAddPayload,
    LinkLimitEntry,
    LinkManagerResponseBody,
    LinkPinBody,
    LinkPlanRemovePayload,
    LinkPlanRemoveResponseBody,
    LinkPlansByIdPayload,
    LinkPlansResponseBody,
    LinkPlanStoredBody,
    LinkSignInBody,
    LinkSignInRedeemPayload,
    LinkSignInRedeemResponseBody,
    LinkSubscriptionBody,
    LinkTokenHashPayload,
    LinkTokenIssueBody,
    LinkTokenRecordBody,
    LinkTokenRecordResponseBody,
    LinkTokensIssuePayload,
    LinkTokensIssueResponseBody,
    LinkUsageRecordBody,
    LinkUsageRecordsPayload,
    LinkUsageRecordsResponseBody,
    LinkUsageWindowBody,
    LinkUserIdPayload,
)
from agent_host.db import LinkApp, LinkGrant, OrganizationCredential
from agent_host.domain import OrganizationRole
from agent_host.execution import SubscriptionOAuthProviderError
from app.dependencies import (
    get_app_settings,
    get_db_session,
    get_supabase_jwt_verifier,
    get_organization_credential_oauth_service,
    get_organization_credential_service,
    get_organization_service,
    require_internal_token,
)
from app.auth import SupabaseJwtVerifier
from app.settings import Settings


def _internal(
    internal_token: str | None = Header(default=None, alias="X-Dari-Internal-Token"),
    settings: Settings = Depends(get_app_settings),
) -> None:
    require_internal_token(settings, internal_token)


router = APIRouter(
    prefix="/internal/link", tags=["internal-link"], dependencies=[Depends(_internal)]
)


def _refusal(status_code: int, code: str, message: str) -> HTTPException:
    return HTTPException(
        status_code=status_code, detail={"code": code, "message": message}
    )


async def _user_key(
    session: AsyncSession, organizations: OrganizationService, api_key: str
) -> str:
    """The user of a personal management key."""
    auth = await organizations.authenticate_api_key(
        session, plaintext_key=api_key, required_key_type=API_KEY_TYPE_MANAGEMENT
    )
    if auth is None:
        raise HTTPException(status_code=401, detail="Invalid Dari API key.")
    # Grants use one person's subscriptions, so only a key that is theirs acts.
    if auth.credential_user_id is None:
        raise _refusal(
            403,
            "permission_denied",
            "Use your personal Dari key, such as the one `dari login` saves.",
        )
    return auth.credential_user_id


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
        raise _refusal(
            403,
            "permission_denied",
            "Only organization owners and admins register Dari Link apps.",
        )
    return auth.organization_id, auth.effective_user_id


def _at(milliseconds: int) -> datetime:
    return datetime.fromtimestamp(milliseconds / 1000, tz=UTC)


def _milliseconds(value: datetime) -> int:
    return round(normalize_utc(value).timestamp() * 1000)


def _optional_milliseconds(value: datetime | None) -> int | None:
    return None if value is None else _milliseconds(value)


def _subscription_body(record: OrganizationCredential) -> LinkSubscriptionBody:
    until = record.unavailable_until
    usage = current_subscription_usage(record)
    return LinkSubscriptionBody(
        id=record.id,
        kind=link_plan_kind(record),
        provider=link_plan_provider(record),
        name=record.name,
        label=record.label,
        account_email=record.safe_metadata.get("account_email"),
        unavailable_until=(
            None
            if until is None or normalize_utc(until) <= datetime.now(tz=UTC)
            else until
        ),
        usage=_usage_windows(usage),
    )


def _usage_windows(usage: SubscriptionUsage | None) -> list[LinkUsageWindowBody]:
    """The windows the plan last reported that have not reset. Usage reported
    without per-window detail has only its binding window, which still counts
    against a plan's share limit, so it is one window here."""
    if usage is None:
        return []
    if not usage.windows:
        left = normalize_utc(usage.resets_at) - datetime.now(tz=UTC)
        return [
            LinkUsageWindowBody(
                minutes=max(1, math.ceil(left.total_seconds() / 60)),
                utilization=usage.utilization,
                resets_at=usage.resets_at,
            )
        ]
    return [
        LinkUsageWindowBody(
            model_family=window.model_family,
            minutes=window.minutes,
            utilization=window.utilization,
            resets_at=window.resets_at,
        )
        for window in usage.windows
    ]


def _budget_body(value: list[dict[str, int]] | None) -> list[LinkBudgetEntry]:
    return [
        LinkBudgetEntry(window_minutes=minutes, max_tokens=tokens)
        for minutes, tokens in parse_link_budget(value)
    ]


def _budget(entries: list[LinkBudgetEntry]) -> list[tuple[int, int]]:
    return [(entry.window_minutes, entry.max_tokens) for entry in entries]


def _limits_body(value: list[dict[str, object]] | None) -> list[LinkLimitEntry]:
    return [
        LinkLimitEntry.model_validate({"credential_id": credential_id, field: amount})
        for credential_id, field, amount in parse_link_limits(value)
    ]


def _limits(entries: list[LinkLimitEntry]) -> list[tuple[str, str, float]]:
    return [
        (entry.credential_id, "max_percent", entry.max_percent)
        if entry.max_percent is not None
        else (entry.credential_id, "monthly_usd", entry.monthly_usd or 0.0)
        for entry in entries
    ]


def _grant_body(grant: LinkGrant, app: LinkApp) -> LinkGrantBody:
    return LinkGrantBody(
        id=grant.id,
        client_id=app.id,
        # A personal endpoint goes by its own name.
        app_name=grant.name or app.name,
        user_id=grant.user_id,
        credential_ids=list(grant.credential_ids),
        created_at=grant.created_at,
        budget=_budget_body(grant.budget),
        limits=_limits_body(grant.credential_limits),
    )


def app_body(app: LinkApp) -> LinkAppBody:
    return LinkAppBody(
        client_id=app.id,
        name=app.name,
        redirect_uris=list(app.redirect_uris),
        confidential=app.client_secret_hash is not None,
    )


# Apps.


@router.post("/apps", status_code=201)
async def register_app(
    payload: LinkAppRegisterPayload,
    session: AsyncSession = Depends(get_db_session),
    organizations: OrganizationService = Depends(get_organization_service),
) -> dict[str, str]:
    """Store an app the gateway registered, owned by the organization of the
    developer's key; without a key, an open registration (RFC 7591)."""
    organization_id, user_id = (
        (None, None)
        if payload.api_key is None
        else await _developer_key(session, organizations, payload.api_key)
    )
    await store_link_app(
        session,
        client_id=payload.client_id,
        name=payload.name,
        redirect_uris=payload.redirect_uris,
        client_secret_hash=payload.client_secret_hash,
        organization_id=organization_id,
        user_id=user_id,
    )
    return {}


@router.post("/apps/record", response_model=LinkAppRecordResponseBody)
async def app_record(
    payload: LinkAppLookupPayload,
    session: AsyncSession = Depends(get_db_session),
) -> LinkAppRecordResponseBody:
    app = await link_app_record(session, payload.client_id)
    return LinkAppRecordResponseBody(
        app=None
        if app is None
        else LinkAppRecordBody(
            **app_body(app).model_dump(), client_secret_hash=app.client_secret_hash
        )
    )


# Users and their plans.


@router.post("/manager", response_model=LinkManagerResponseBody)
async def manager(
    payload: LinkApiKeyPayload,
    session: AsyncSession = Depends(get_db_session),
    organizations: OrganizationService = Depends(get_organization_service),
    verifier: SupabaseJwtVerifier = Depends(get_supabase_jwt_verifier),
) -> LinkManagerResponseBody:
    """Who manages their own grants: the user of a personal management key,
    or of a signed-in session, as the Dari app calls with."""
    if payload.api_key.count(".") == 2:
        try:
            subject = verifier.verify_access_token(payload.api_key).subject
            user_id = await organizations.require_user_id(
                session, supabase_user_id=subject
            )
        except (jwt.PyJWTError, PermissionError) as exc:
            raise HTTPException(
                status_code=401, detail="Missing or invalid user session."
            ) from exc
        return LinkManagerResponseBody(user_id=user_id)
    return LinkManagerResponseBody(
        user_id=await _user_key(session, organizations, payload.api_key)
    )


@router.post("/plans", response_model=LinkPlansResponseBody)
async def plans(
    payload: LinkUserIdPayload,
    session: AsyncSession = Depends(get_db_session),
) -> LinkPlansResponseBody:
    return LinkPlansResponseBody(
        plans=[
            _subscription_body(record)
            for record in await user_link_plans(session, user_id=payload.user_id)
        ]
    )


@router.post("/plans/by-id", response_model=LinkPlansResponseBody)
async def plans_by_id(
    payload: LinkPlansByIdPayload,
    session: AsyncSession = Depends(get_db_session),
) -> LinkPlansResponseBody:
    return LinkPlansResponseBody(
        plans=[
            _subscription_body(record)
            for record in await link_plans_by_id(session, payload.credential_ids)
        ]
    )


@router.post("/plans/remove", response_model=LinkPlanRemoveResponseBody)
async def remove_plan(
    payload: LinkPlanRemovePayload,
    session: AsyncSession = Depends(get_db_session),
) -> LinkPlanRemoveResponseBody:
    return LinkPlanRemoveResponseBody(
        removed=await remove_link_plan(
            session, user_id=payload.user_id, credential_id=payload.credential_id
        )
    )


@router.post("/keys", response_model=LinkPlanStoredBody)
async def add_key(
    payload: LinkKeyAddPayload,
    session: AsyncSession = Depends(get_db_session),
    credentials: OrganizationCredentialService = Depends(
        get_organization_credential_service
    ),
) -> LinkPlanStoredBody:
    """Store one of a user's provider API keys once its provider accepts it."""
    try:
        key = await credentials.accept_user_api_key(
            provider=payload.provider, api_key=payload.api_key
        )
    except ValueError as exc:
        raise _refusal(400, "invalid_request", str(exc)) from exc
    record = await credentials.add_user_api_key(
        session, user_id=payload.user_id, key=key
    )
    return LinkPlanStoredBody(user_id=payload.user_id, credential_id=record.id)


@router.post("/connect/start", response_model=LinkConnectStartResponseBody)
async def connect_start(
    payload: LinkConnectStartPayload,
    oauth: OrganizationCredentialOAuthService = Depends(
        get_organization_credential_oauth_service
    ),
) -> LinkConnectStartResponseBody:
    """Start a subscription's provider flow, bound to no user yet."""
    try:
        started = await oauth.start_link(payload.kind)
    except SubscriptionOAuthProviderError as exc:
        raise _refusal(502, "provider_error", str(exc)) from exc
    return LinkConnectStartResponseBody(
        session=started.session_token,
        authorization_url=started.authorization_url,
        user_code=started.user_code,
    )


@router.post("/connect/complete", response_model=LinkPlanStoredBody)
async def connect_complete(
    payload: LinkConnectCompletePayload,
    session: AsyncSession = Depends(get_db_session),
    oauth: OrganizationCredentialOAuthService = Depends(
        get_organization_credential_oauth_service
    ),
) -> LinkPlanStoredBody:
    """Store the subscription a provider flow returned as the user's.

    Both ids are null while a device-code approval is still pending.
    """
    try:
        credential = await oauth.complete_link(
            session_token=payload.session,
            authorization_response=payload.authorization_response,
        )
    except ValueError as exc:
        if "still pending" in str(exc):
            return LinkPlanStoredBody(user_id=None, credential_id=None)
        raise _refusal(400, "invalid_request", str(exc)) from exc
    except SubscriptionOAuthProviderError as exc:
        raise _refusal(502, "provider_error", str(exc)) from exc
    user_id = payload.user_id
    organization_id = await personal_organization_id(session, user_id)
    if organization_id is None:
        raise _refusal(
            400, "invalid_request", "This user has no personal organization."
        )
    stored = await oauth.store_link_subscription(
        session, organization_id, user_id=user_id, credential=credential
    )
    return LinkPlanStoredBody(user_id=user_id, credential_id=stored.id)


@router.post("/sign-in/redeem", response_model=LinkSignInRedeemResponseBody)
async def redeem_sign_in(
    payload: LinkSignInRedeemPayload,
    oauth: OrganizationCredentialOAuthService = Depends(
        get_organization_credential_oauth_service
    ),
) -> LinkSignInRedeemResponseBody:
    """Who a sign-in ticket the Dari app sealed names, for which state."""
    sign_in = await oauth.read_link_sign_in_ticket(payload.ticket)
    return LinkSignInRedeemResponseBody(
        sign_in=None
        if sign_in is None
        else LinkSignInBody(
            user_id=sign_in["user_id"],
            state=sign_in["state"],
            issued_at=sign_in["issued_at"],
        )
    )


# Grants.


@router.post("/grants/list", response_model=LinkGrantsResponseBody)
async def list_grants(
    payload: LinkGrantsListPayload,
    session: AsyncSession = Depends(get_db_session),
) -> LinkGrantsResponseBody:
    return LinkGrantsResponseBody(
        grants=[
            _grant_body(grant, app)
            for grant, app in await list_link_grants(session, user_id=payload.user_id)
        ]
    )


@router.post("/grants/get", response_model=LinkGrantResponseBody)
async def get_grant(
    payload: LinkGrantIdPayload,
    session: AsyncSession = Depends(get_db_session),
) -> LinkGrantResponseBody:
    found = await live_link_grant(session, payload.grant_id)
    return LinkGrantResponseBody(grant=None if found is None else _grant_body(*found))


@router.post("/grants/save", response_model=LinkGrantSaveResponseBody)
async def save_grant(
    payload: LinkGrantSavePayload,
    session: AsyncSession = Depends(get_db_session),
) -> LinkGrantSaveResponseBody:
    return LinkGrantSaveResponseBody(
        grant_id=await save_link_grant(
            session,
            grant_id=payload.grant_id,
            user_id=payload.user_id,
            client_id=payload.client_id,
            redirect_uri=payload.redirect_uri,
            code_hash=payload.code_hash,
            code_challenge=payload.code_challenge,
            code_expires_at=_at(payload.code_expires_at),
            credential_ids=payload.credential_ids,
            budget=_budget(payload.budget),
            limits=_limits(payload.limits),
            now=_at(payload.now),
        )
    )


@router.post("/grants/update", response_model=LinkGrantUpdateResponseBody)
async def update_grant(
    payload: LinkGrantUpdatePayload,
    session: AsyncSession = Depends(get_db_session),
) -> LinkGrantUpdateResponseBody:
    return LinkGrantUpdateResponseBody(
        updated=await update_link_grant(
            session,
            grant_id=payload.grant_id,
            credential_ids=payload.credential_ids,
            budget=None if payload.budget is None else _budget(payload.budget),
            limits=None if payload.limits is None else _limits(payload.limits),
            name=payload.name,
        )
    )


@router.post("/grants/create-endpoint", response_model=LinkGrantSaveResponseBody)
async def create_endpoint(
    payload: LinkEndpointCreatePayload,
    session: AsyncSession = Depends(get_db_session),
) -> LinkGrantSaveResponseBody:
    grant_id = await create_link_endpoint(
        session,
        user_id=payload.user_id,
        name=payload.name,
        credential_ids=payload.credential_ids,
        limits=_limits(payload.limits),
        key=_issues([payload.key])[0],
        now=_at(payload.now),
    )
    if grant_id is None:
        raise _refusal(
            400, "invalid_request", "You have no personal organization to route in."
        )
    return LinkGrantSaveResponseBody(grant_id=grant_id)


@router.post("/grants/budget-uses", response_model=LinkBudgetUsesResponseBody)
async def budget_uses(
    payload: LinkBudgetUsesPayload,
    session: AsyncSession = Depends(get_db_session),
) -> LinkBudgetUsesResponseBody:
    return LinkBudgetUsesResponseBody(
        uses=[
            LinkBudgetUseBody(
                at=_milliseconds(row.received_at),
                input_tokens=row.input_tokens,
                output_tokens=row.output_tokens,
                cache_read_tokens=row.cache_read_tokens,
                cache_write_tokens=row.cache_write_tokens,
                cost_usd=None if row.cost_usd is None else float(row.cost_usd),
                credential_id=row.credential_id,
            )
            for row in await link_grant_budget_uses(
                session, grant_id=payload.grant_id, since=_at(payload.since)
            )
        ]
    )


@router.post("/grant/end", response_model=LinkGrantRevokeResponseBody)
async def end_grant(
    payload: LinkGrantEndPayload,
    session: AsyncSession = Depends(get_db_session),
) -> LinkGrantRevokeResponseBody:
    return LinkGrantRevokeResponseBody(
        revoked=await end_link_grant(
            session, grant_id=payload.grant_id, by=payload.by, now=_at(payload.now)
        )
    )


@router.post("/grant/usage", response_model=LinkUsageRecordsResponseBody)
async def grant_usage(
    payload: LinkUsageRecordsPayload,
    session: AsyncSession = Depends(get_db_session),
) -> LinkUsageRecordsResponseBody:
    return LinkUsageRecordsResponseBody(
        records=[
            LinkUsageRecordBody(
                status=status,
                model=row.model,
                thinking=row.thinking,
                tags=row.tags,
                input_tokens=row.input_tokens,
                output_tokens=row.output_tokens,
                cache_read_tokens=row.cache_read_tokens,
                cache_write_tokens=row.cache_write_tokens,
            )
            for row, status in await link_usage_records(
                session,
                grant_id=payload.grant_id,
                since=None if payload.since is None else normalize_utc(payload.since),
                until=None if payload.until is None else normalize_utc(payload.until),
                request_id=payload.request_id,
            )
        ]
    )


# Codes and tokens.


def _issues(tokens: list[LinkTokenIssueBody]) -> list[LinkTokenIssue]:
    return [
        LinkTokenIssue(
            token_hash=token.token_hash,
            kind=token.kind,
            expires_at=None if token.expires_at is None else _at(token.expires_at),
            pins=None
            if token.pins is None
            else [pin.model_dump() for pin in token.pins],
            tags=token.tags,
        )
        for token in tokens
    ]


@router.post("/codes/redeem", response_model=LinkCodeRedeemResponseBody)
async def redeem_code(
    payload: LinkCodeRedeemPayload,
    session: AsyncSession = Depends(get_db_session),
) -> LinkCodeRedeemResponseBody:
    return LinkCodeRedeemResponseBody(
        grant_id=await redeem_link_code(
            session,
            code_hash=payload.code_hash,
            client_id=payload.client_id,
            redirect_uri=payload.redirect_uri,
            code_challenge=payload.code_challenge,
            tokens=_issues(payload.tokens),
            now=_at(payload.now),
        )
    )


@router.post("/tokens/record", response_model=LinkTokenRecordResponseBody)
async def token_record(
    payload: LinkTokenHashPayload,
    session: AsyncSession = Depends(get_db_session),
) -> LinkTokenRecordResponseBody:
    found = await link_token_record(session, payload.token_hash)
    if found is None:
        return LinkTokenRecordResponseBody(token=None)
    token, grant, usable = found
    return LinkTokenRecordResponseBody(
        token=LinkTokenRecordBody(
            kind=token.kind,
            expires_at=_optional_milliseconds(token.expires_at),
            rotated_at=_optional_milliseconds(token.rotated_at),
            pins=None
            if token.kind != "child"
            else [LinkPinBody.model_validate(pin) for pin in token.pins or []],
            tags=token.tags,
            grant_id=grant.id,
            client_id=grant.app_id,
            credential_ids=list(grant.credential_ids),
            budget=_budget_body(grant.budget),
            limits=_limits_body(grant.credential_limits),
            revoked_at=_optional_milliseconds(grant.revoked_at),
            revoked_by=grant.revoked_by,
            usable=usable,
        )
    )


@router.post("/tokens/issue", response_model=LinkTokensIssueResponseBody)
async def issue_tokens(
    payload: LinkTokensIssuePayload,
    session: AsyncSession = Depends(get_db_session),
) -> LinkTokensIssueResponseBody:
    return LinkTokensIssueResponseBody(
        result=await issue_link_tokens(
            session,
            grant_id=payload.grant_id,
            tokens=_issues(payload.tokens),
            rotate=payload.rotate,
            now=_at(payload.now),
            forget_before=_at(payload.forget_before),
        )
    )


@router.post("/tokens/delete", status_code=204)
async def delete_token(
    payload: LinkTokenHashPayload,
    session: AsyncSession = Depends(get_db_session),
) -> None:
    await delete_link_token(session, payload.token_hash)
