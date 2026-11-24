"""Dari Link on the control plane: what stores its apps, grants, and tokens.

Every Link rule (consent, sign-in, plans, budgets, the token
protocol, grant management) is the gateway's, in
``dari/packages/gateway/src/link/``; the routing service runs it over the
storage steps here, each one atomic, which decide nothing. A grant routes
through its user's personal organization's default router on only its plans:
never an organization key, a managed key, or credits. Its requests are stored
with zero data retention.

Every token is its own row holding only the token's SHA-256. Link tokens are
not organization API keys, so every endpoint that authenticates an API key
refuses them.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from sqlalchemy import ColumnElement, and_, delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.application.routing_internal import RoutingInternalClient
from agent_host.contracts import RoutingRequestLinkIngest
from agent_host.contracts.helpers.datetimes import normalize_utc
from agent_host.db import (
    LinkApp,
    LinkGrant,
    LinkToken,
    LinkUsage,
    Organization,
    OrganizationCredential,
    OrganizationMembership,
    RoutingRequest,
)

LinkRevoker = Literal["user", "app", "reuse_detected"]

# The kind of plan a provider API key is; a subscription's kind is its OAuth
# provider, such as ``openai_codex``.
LINK_API_KEY = "api_key"


def link_plan_kind(record: OrganizationCredential) -> str:
    """A subscription's OAuth provider, or ``api_key`` for an API key."""
    return record.oauth_provider or LINK_API_KEY


def link_plan_provider(record: OrganizationCredential) -> str:
    """A subscription's OAuth provider, or the provider an API key is for."""
    return record.oauth_provider or record.provider or ""


class LinkGrantError(ValueError):
    """A request about a Link app the control plane refuses, with its error code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class AuthenticatedLinkGrant:
    id: str
    app_id: str
    user_id: str
    organization_id: str
    credential_ids: frozenset[str]
    # Whether the grant's requests keep their content; false means ZDR.
    save_history: bool = False
    # Set for a child token: the models it serves, each with its pinned
    # thinking (None when not pinned).
    pins: tuple[tuple[str, str | None], ...] | None = None
    tags: dict[str, str] | None = None


# Apps.


@dataclass(frozen=True, slots=True)
class NewLinkApp:
    """An app as the gateway made it; a confidential one's secret is here once."""

    client_id: str
    name: str
    redirect_uris: list[str]
    client_secret: str | None
    client_secret_hash: str | None


class RoutingLinkApps:
    """The gateway, through the routing service, checks and makes every app
    and client secret; the console only stores what it made."""

    def __init__(self, routing: RoutingInternalClient) -> None:
        self._routing = routing

    async def new_app(
        self, *, name: str, redirect_uris: list[str], confidential: bool
    ) -> NewLinkApp:
        """An app made from this metadata; LinkGrantError when it is refused."""
        made = await self._post(
            "/internal/link/apps/new",
            {
                "name": name,
                "redirect_uris": redirect_uris,
                "confidential": confidential,
            },
        )
        return NewLinkApp(
            client_id=made["client_id"],
            name=made["name"],
            redirect_uris=list(made["redirect_uris"]),
            client_secret=made["client_secret"],
            client_secret_hash=made["client_secret_hash"],
        )

    async def new_client_secret(self) -> tuple[str, str]:
        """A new client secret, and its hash."""
        made = await self._post("/internal/link/client-secrets/new", {})
        return made["client_secret"], made["client_secret_hash"]

    async def _post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        response = await self._routing.post(
            path, body, timeout=15.0, purpose="register Dari Link apps"
        )
        if response.status_code == 400:
            raise LinkGrantError("invalid_request", response.json()["error"]["message"])
        response.raise_for_status()
        return response.json()


async def store_link_app(
    session: AsyncSession,
    *,
    client_id: str,
    name: str,
    redirect_uris: list[str],
    client_secret_hash: str | None,
    organization_id: str | None,
    user_id: str | None,
) -> LinkApp:
    """Store an app as given; an open registration (RFC 7591) has no owner."""
    app = LinkApp(
        id=client_id,
        organization_id=organization_id,
        created_by_user_id=user_id,
        name=name,
        redirect_uris=redirect_uris,
        client_secret_hash=client_secret_hash,
    )
    session.add(app)
    await session.commit()
    return app


async def register_link_app(
    session: AsyncSession,
    *,
    apps: RoutingLinkApps,
    organization_id: str,
    user_id: str,
    name: str,
    redirect_uris: list[str],
    confidential: bool = False,
) -> tuple[LinkApp, str | None]:
    """Register an organization's app from the Dari app, as the gateway makes it.

    A confidential app gets a client secret, returned this once.
    """
    made = await apps.new_app(
        name=name, redirect_uris=redirect_uris, confidential=confidential
    )
    app = await store_link_app(
        session,
        client_id=made.client_id,
        name=made.name,
        redirect_uris=made.redirect_uris,
        client_secret_hash=made.client_secret_hash,
        organization_id=organization_id,
        user_id=user_id,
    )
    return app, made.client_secret


async def list_link_apps(
    session: AsyncSession, *, organization_id: str
) -> list[LinkApp]:
    """The apps an organization registered, oldest first."""
    return list(
        await session.scalars(
            select(LinkApp)
            .where(LinkApp.organization_id == organization_id)
            .order_by(LinkApp.created_at.asc(), LinkApp.id.asc())
        )
    )


async def disable_link_app(
    session: AsyncSession, *, organization_id: str, client_id: str
) -> bool:
    """Disable one of the organization's apps and revoke every grant of it.

    A disabled app has no record, so the gateway refuses it consent and every
    token request. False when the organization registered no app by that id.
    """
    app = await session.get(LinkApp, client_id)
    if app is None or app.organization_id != organization_id:
        return False
    if app.disabled_at is None:
        app.disabled_at = datetime.now(tz=UTC)
        for grant in await session.scalars(
            select(LinkGrant)
            .where(LinkGrant.app_id == app.id, LinkGrant.revoked_at.is_(None))
            .with_for_update()
        ):
            await _revoke(session, grant, "app")
        await session.commit()
    return True


async def rotate_link_app_secret(
    session: AsyncSession,
    *,
    apps: RoutingLinkApps,
    organization_id: str,
    client_id: str,
) -> str | None:
    """A new client secret for one of the organization's confidential apps.

    The old secret stops working at once; the new one is returned this once.
    None when the organization registered no app by that id.
    """
    app = await session.get(LinkApp, client_id)
    if app is None or app.organization_id != organization_id:
        return None
    if app.disabled_at is not None:
        raise LinkGrantError("invalid_request", f"{app.name} is disabled.")
    if app.client_secret_hash is None:
        raise LinkGrantError(
            "invalid_request", f"{app.name} is a public app with no client secret."
        )
    client_secret, app.client_secret_hash = await apps.new_client_secret()
    await session.commit()
    return client_secret


# Users and their plans.


async def user_link_plans(
    session: AsyncSession, *, user_id: str
) -> list[OrganizationCredential]:
    """The user's subscriptions and own API keys, in connection order."""
    return await _live_user_plans(
        session, OrganizationCredential.owner_user_id == user_id
    )


async def link_plans_by_id(
    session: AsyncSession, credential_ids: list[str]
) -> list[OrganizationCredential]:
    """The live user plans among these ids, whoever owns them, in connection order."""
    if not credential_ids:
        return []
    return await _live_user_plans(
        session, OrganizationCredential.id.in_(credential_ids)
    )


async def _live_user_plans(
    session: AsyncSession, condition: ColumnElement[bool]
) -> list[OrganizationCredential]:
    return list(
        await session.scalars(
            select(OrganizationCredential)
            .where(
                condition,
                OrganizationCredential.scope == "user",
                OrganizationCredential.deleted_at.is_(None),
            )
            .order_by(
                OrganizationCredential.created_at.asc(),
                OrganizationCredential.id.asc(),
            )
        )
    )


# Grants.


@dataclass(frozen=True)
class LinkConnection:
    """A live grant of one of an organization's apps, and what it has used."""

    grant: LinkGrant
    app: LinkApp
    plans: list[OrganizationCredential]
    requests: int
    # Input + output + cache read + cache write, as a budget counts them.
    tokens: int
    last_used_at: datetime | None


@dataclass(frozen=True)
class LinkConnectionTotals:
    """Every live grant of an organization's apps, and what they used."""

    connections: int
    requests: int
    tokens: int


async def list_link_connections(
    session: AsyncSession, *, organization_id: str, limit: int
) -> tuple[list[LinkConnection], LinkConnectionTotals]:
    """The newest live grants of the organization's apps, each with its plans
    and what its requests used; and the totals over every live grant."""
    live = and_(
        LinkApp.organization_id == organization_id, LinkGrant.revoked_at.is_(None)
    )
    tokens_used = (
        LinkUsage.input_tokens
        + LinkUsage.output_tokens
        + LinkUsage.cache_read_tokens
        + LinkUsage.cache_write_tokens
    )
    connections = await session.scalar(
        select(func.count())
        .select_from(LinkGrant)
        .join(LinkApp, LinkApp.id == LinkGrant.app_id)
        .where(live)
    )
    requests, tokens = (
        await session.execute(
            select(func.count(), func.sum(tokens_used))
            .select_from(LinkUsage)
            .join(LinkGrant, LinkGrant.id == LinkUsage.grant_id)
            .join(LinkApp, LinkApp.id == LinkGrant.app_id)
            .where(live)
        )
    ).one()
    used = (
        select(
            LinkUsage.grant_id,
            func.count().label("requests"),
            func.sum(tokens_used).label("tokens"),
            func.max(LinkUsage.received_at).label("last_used_at"),
        )
        .group_by(LinkUsage.grant_id)
        .subquery()
    )
    rows = (
        await session.execute(
            select(
                LinkGrant, LinkApp, used.c.requests, used.c.tokens, used.c.last_used_at
            )
            .join(LinkApp, LinkApp.id == LinkGrant.app_id)
            .outerjoin(used, used.c.grant_id == LinkGrant.id)
            .where(live)
            .order_by(LinkGrant.created_at.desc(), LinkGrant.id.desc())
            .limit(limit)
        )
    ).all()
    plans = {
        plan.id: plan
        for plan in await link_plans_by_id(
            session,
            list({id for grant, *_ in rows for id in grant.credential_ids}),
        )
    }
    return (
        [
            LinkConnection(
                grant=grant,
                app=app,
                plans=[plans[id] for id in grant.credential_ids if id in plans],
                requests=int(requests or 0),
                tokens=int(tokens or 0),
                last_used_at=(
                    None if last_used_at is None else normalize_utc(last_used_at)
                ),
            )
            for grant, app, requests, tokens, last_used_at in rows
        ],
        LinkConnectionTotals(
            connections=int(connections or 0),
            requests=int(requests or 0),
            tokens=int(tokens or 0),
        ),
    )


async def authenticated_link_grant(
    session: AsyncSession,
    *,
    grant_id: str,
    pins: list[tuple[str, str | None]] | None,
    tags: dict[str, str] | None,
    credential_ids: list[str] | None = None,
) -> AuthenticatedLinkGrant | None:
    """The live grant the routing service authenticated by one of its tokens,
    for the router resolve. With ``credential_ids``, only those of its plans
    and keys serve: the gateway leaves out the ones at their monthly limit.

    None for an unknown or revoked grant, and when its user no longer belongs
    to its organization.
    """
    grant = await session.get(LinkGrant, grant_id)
    if (
        grant is None
        or grant.revoked_at is not None
        or not await _grant_usable(session, grant)
    ):
        return None
    return AuthenticatedLinkGrant(
        id=grant.id,
        app_id=grant.app_id,
        user_id=grant.user_id,
        organization_id=grant.organization_id,
        credential_ids=frozenset(grant.credential_ids)
        if credential_ids is None
        else frozenset(grant.credential_ids) & frozenset(credential_ids),
        save_history=grant.save_history,
        pins=None if pins is None else tuple(pins),
        tags=tags,
    )


# Codes and tokens.


# Usage.


def link_usage_row(
    link: RoutingRequestLinkIngest, request: RoutingRequest
) -> LinkUsage:
    """The usage row of a Dari Link request, from its routing request row."""
    return LinkUsage(
        routing_request_id=request.id,
        grant_id=link.grant_id,
        received_at=request.received_at,
        model=request.selected_model,
        thinking=link.thinking,
        tags=link.tags,
        input_tokens=request.provider_input_tokens or 0,
        output_tokens=request.provider_output_tokens or 0,
        cache_read_tokens=request.provider_cache_read_tokens or 0,
        cache_write_tokens=request.provider_cache_write_tokens or 0,
        cost_usd=link.cost_usd,
        credential_id=link.credential_id,
    )


async def _grant_usable(session: AsyncSession, grant: LinkGrant) -> bool:
    """Whether the grant's organization still exists with its user in it."""
    organization = await session.get(Organization, grant.organization_id)
    if organization is None or organization.deleted_at is not None:
        return False
    member = await session.scalar(
        select(OrganizationMembership.user_id).where(
            OrganizationMembership.organization_id == grant.organization_id,
            OrganizationMembership.user_id == grant.user_id,
        )
    )
    return member is not None


async def _revoke(
    session: AsyncSession,
    grant: LinkGrant,
    by: LinkRevoker,
    now: datetime | None = None,
) -> None:
    """End a grant: its code and refresh tokens go; the rest stop working."""
    grant.revoked_at = now or datetime.now(tz=UTC)
    grant.revoked_by = by
    grant.code_hash = None
    await session.execute(
        delete(LinkToken).where(
            LinkToken.grant_id == grant.id, LinkToken.kind == "refresh"
        )
    )
