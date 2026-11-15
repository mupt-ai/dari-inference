"""Dari Link: OAuth grants that let a registered app route one user's requests.

A user approves a grant for an app on chosen personal subscriptions and their
own provider API keys. The app redeems the grant's one-time code (PKCE S256,
checked by the gateway, which passes the verifier's challenge here) for tokens
that route through the user's personal organization's default router on only
those plans: never an organization key, a managed key, or credits. Unless the
user lets the grant save history, its requests are stored with zero data
retention.

Every token is its own row holding only the token's SHA-256:

- an access token lasts an hour, whatever is issued after it;
- a refresh token does not expire. A public client's rotates on use:
  presenting the rotated one again within a minute is refused as a lost race,
  and later reuse revokes the grant. A confidential client, which also proves
  its secret, keeps its own;
- a child token serves one model for up to twelve hours and cannot refresh
  or mint.

Revoking the grant stops them all at once. Link tokens are not organization
API keys, so every endpoint that authenticates an API key refuses them.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
import hashlib
import secrets
from typing import Literal
from urllib.parse import urlsplit

from sqlalchemy import and_, delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.application.credentials import live_user_subscriptions
from agent_host.application.routing_model_catalog import (
    catalog_document,
    provider_label,
)
from agent_host.application.routing_model_catalog.gateways import GATEWAYS
from agent_host.application.link_budget import (
    BudgetStanding,
    link_budget_standings,
    over_budget_until,
    parse_budget,
    valid_budget,
)
from agent_host.contracts import RoutingRequestLinkIngest, SubscriptionOAuthProvider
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
from agent_host.domain import generate_prefixed_id

LINK_ACCESS_TOKEN_PREFIX = "dlk_at_"
LINK_CHILD_TOKEN_PREFIX = "dlk_ct_"
# The tokens a request may present as its key.
LINK_TOKEN_PREFIXES = (LINK_ACCESS_TOKEN_PREFIX, LINK_CHILD_TOKEN_PREFIX)
_REFRESH_TOKEN_PREFIX = "dlk_rt_"
_CODE_PREFIX = "dlk_code_"
_CLIENT_SECRET_PREFIX = "dlk_cs_"
LINK_ACCESS_TOKEN_TTL = timedelta(hours=1)
_CODE_TTL = timedelta(minutes=10)
# A rotated refresh token presented again this soon lost a race with its own
# rotation (two instances, or a retry after a lost response); later, it leaked.
LINK_REFRESH_RACE = timedelta(seconds=60)
# Expired tokens are kept this long so they are told apart from unknown ones.
_TOKEN_RETENTION = timedelta(days=1)

LinkRevoker = Literal["user", "app", "reuse_detected"]

# The kind of plan a provider API key is; a subscription's kind is its OAuth
# provider, such as ``openai_codex``.
LINK_API_KEY = "api_key"
# The only client a kind of plan serves; a plan not listed serves any app.
LINK_PLAN_ONLY_CLIENT = {
    "anthropic_claude_code": "claude_code",
    "meta_muse": "muse_code",
}
# What each kind of subscription is called on screen.
_PLAN_TITLES = {
    "anthropic_claude_code": "Claude",
    "openai_codex": "ChatGPT",
    "meta_muse": "Meta Muse",
    "opencode_go": "OpenCode Go",
}
LINK_SUBSCRIPTION_KINDS = tuple(_PLAN_TITLES)
_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


def valid_link_redirect_uri(value: str) -> bool:
    """Whether an app may register this redirect URI: https, or http on loopback."""
    try:
        url = urlsplit(value)
        host = url.hostname
    except ValueError:
        return False
    if not host or url.fragment or url.username or url.password:
        return False
    return url.scheme == "https" or (url.scheme == "http" and host in _LOOPBACK_HOSTS)


def link_plan_usable(provider: str | None, clients: list[str]) -> bool:
    """Whether an app that runs ``clients`` can use a plan of this kind."""
    only = LINK_PLAN_ONLY_CLIENT.get(provider or "")
    return only is None or only in clients


def link_key_providers() -> list[str]:
    """Whose API keys a user may add: each catalog model's provider, then the gateways."""
    providers = dict.fromkeys(
        model.default_provider for model in catalog_document().models
    )
    return [*providers, *GATEWAYS]


def link_plan_kind(record: OrganizationCredential) -> str:
    """A subscription's OAuth provider, or ``api_key`` for an API key."""
    return record.oauth_provider or LINK_API_KEY


def link_plan_title(record: OrganizationCredential) -> str:
    """What to call a plan on screen: "ChatGPT", or a key's provider, "OpenRouter"."""
    if record.oauth_provider is None:
        return provider_label(record.provider or "")
    return _PLAN_TITLES.get(record.oauth_provider, record.oauth_provider)


def link_plan_wanted(
    record: OrganizationCredential, *, plans: list[str], key_providers: list[str]
) -> bool:
    """Whether an app that asked for these kinds and key providers wants this plan.

    An empty list asks for any.
    """
    kind = link_plan_kind(record)
    if plans and kind not in plans:
        return False
    return kind != LINK_API_KEY or not key_providers or record.provider in key_providers


class LinkGrantError(ValueError):
    """An OAuth request the grant protocol refuses, with its error code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class LinkTokenRejectedError(Exception):
    """A link token that is dead: expired, or of a revoked grant.

    ``code`` is ``link_token_expired`` or ``grant_revoked``; a revoked grant
    says who ended it and when.
    """

    def __init__(
        self,
        code: str,
        message: str,
        *,
        revoked_by: str | None = None,
        revoked_at: datetime | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.revoked_by = revoked_by
        self.revoked_at = revoked_at


@dataclass(frozen=True, slots=True)
class LinkTokens:
    access_token: str
    refresh_token: str
    expires_in: int


@dataclass(frozen=True, slots=True)
class LinkChildToken:
    access_token: str
    expires_in: int
    grant_id: str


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


async def register_link_app(
    session: AsyncSession,
    *,
    organization_id: str | None,
    user_id: str | None,
    name: str,
    redirect_uris: list[str],
    confidential: bool = False,
) -> tuple[LinkApp, str | None]:
    """Register an app; an open registration (RFC 7591) has no owner.

    A confidential app gets a client secret, returned this once.
    """
    if not redirect_uris or not all(
        valid_link_redirect_uri(uri) for uri in redirect_uris
    ):
        raise LinkGrantError(
            "invalid_redirect_uri",
            "Each redirect URI must be https, or http on localhost, with no fragment.",
        )
    client_secret = _secret(_CLIENT_SECRET_PREFIX) if confidential else None
    app = LinkApp(
        id=generate_prefixed_id("lnk"),
        organization_id=organization_id,
        created_by_user_id=user_id,
        name=name,
        redirect_uris=redirect_uris,
        client_secret_hash=None if client_secret is None else _hash(client_secret),
    )
    session.add(app)
    await session.commit()
    return app, client_secret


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

    A disabled app is refused consent and every token request. False when the
    organization registered no app by that id.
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
    session: AsyncSession, *, organization_id: str, client_id: str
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
    client_secret = _secret(_CLIENT_SECRET_PREFIX)
    app.client_secret_hash = _hash(client_secret)
    await session.commit()
    return client_secret


async def user_link_plans(
    session: AsyncSession, *, user_id: str
) -> list[OrganizationCredential]:
    """The user's subscriptions and own API keys, in connection order."""
    return list(
        await session.scalars(
            select(OrganizationCredential)
            .where(
                OrganizationCredential.scope == "user",
                OrganizationCredential.owner_user_id == user_id,
                OrganizationCredential.deleted_at.is_(None),
            )
            .order_by(
                OrganizationCredential.created_at.asc(),
                OrganizationCredential.id.asc(),
            )
        )
    )


async def approve_link_grant(
    session: AsyncSession,
    *,
    user_id: str,
    organization_id: str,
    client_id: str,
    redirect_uri: str,
    code_challenge: str,
    credential_ids: list[str],
    budget: list[tuple[int, float]] | None = None,
    clients: list[str] | None = None,
    plans: list[str] | None = None,
    key_providers: list[str] | None = None,
    grant_id: str | None = None,
    save_history: bool = False,
) -> str:
    """Create a grant on the user's chosen plans and API keys; return its code.

    With ``clients`` (what the app says it runs), ``plans`` (the kinds it
    asked to connect), and ``key_providers`` (whose keys it asked for), a
    chosen plan the app cannot use or did not ask for is refused. With
    ``grant_id`` (update mode), change that live grant of the user's for this
    app in place instead: same id, its tokens keep working, and the code
    redeems for more tokens of it. Unless ``save_history``, the grant's
    requests are stored with zero data retention.
    """
    app = await session.get(LinkApp, client_id)
    if (
        app is None
        or app.disabled_at is not None
        or redirect_uri not in app.redirect_uris
    ):
        raise LinkGrantError("invalid_client", "Unknown app or redirect URI.")
    owned = {
        record.id: record for record in await user_link_plans(session, user_id=user_id)
    }
    chosen = set(credential_ids)
    if not chosen or not chosen <= owned.keys():
        raise LinkGrantError(
            "invalid_request",
            "Choose one or more of your connected plans or API keys.",
        )
    for credential_id in chosen:
        record = owned[credential_id]
        if not link_plan_wanted(
            record, plans=plans or [], key_providers=key_providers or []
        ) or (
            clients is not None and not link_plan_usable(record.oauth_provider, clients)
        ):
            raise LinkGrantError(
                "invalid_request", f"{app.name} cannot use one of the plans you chose."
            )
    if budget is not None and not valid_budget(budget):
        raise LinkGrantError("invalid_request", "That budget is not valid.")
    code = _secret(_CODE_PREFIX)
    if grant_id is not None:
        grant = await user_link_grant(
            session, user_id=user_id, grant_id=grant_id, client_id=app.id
        )
        if grant is None:
            raise LinkGrantError(
                "invalid_request", f"You have no connection to {app.name} by that id."
            )
        grant.credential_ids = sorted(chosen)
        grant.budget = _budget_json(budget or [])
        grant.save_history = save_history
        grant.code_hash = _hash(code)
        grant.code_challenge = code_challenge
        grant.redirect_uri = redirect_uri
        grant.code_expires_at = datetime.now(tz=UTC) + _CODE_TTL
        await session.commit()
        return code
    session.add(
        LinkGrant(
            id=generate_prefixed_id("lgr"),
            app_id=app.id,
            user_id=user_id,
            organization_id=organization_id,
            credential_ids=sorted(chosen),
            code_hash=_hash(code),
            code_challenge=code_challenge,
            redirect_uri=redirect_uri,
            code_expires_at=datetime.now(tz=UTC) + _CODE_TTL,
            budget=_budget_json(budget or []),
            save_history=save_history,
        )
    )
    await session.commit()
    return code


async def user_link_grant(
    session: AsyncSession, *, user_id: str, grant_id: str, client_id: str
) -> LinkGrant | None:
    """The user's live grant for this app by id, locked for update; else None."""
    return await session.scalar(
        select(LinkGrant)
        .where(
            LinkGrant.id == grant_id,
            LinkGrant.user_id == user_id,
            LinkGrant.app_id == client_id,
            LinkGrant.revoked_at.is_(None),
        )
        .with_for_update()
    )


async def exchange_link_code(
    session: AsyncSession,
    *,
    client_id: str,
    client_secret: str | None = None,
    code: str,
    redirect_uri: str,
    code_challenge: str,
) -> LinkTokens:
    """Redeem a code once for the grant's first tokens."""
    await _authenticate_client(session, client_id, client_secret)
    now = datetime.now(tz=UTC)
    grant = await session.scalar(
        select(LinkGrant).where(LinkGrant.code_hash == _hash(code)).with_for_update()
    )
    if (
        grant is None
        or grant.revoked_at is not None
        or grant.app_id != client_id
        or grant.redirect_uri != redirect_uri
        or grant.code_expires_at is None
        or normalize_utc(grant.code_expires_at) <= now
        or not secrets.compare_digest(grant.code_challenge or "", code_challenge)
    ):
        raise LinkGrantError(
            "invalid_grant",
            "The authorization code is invalid, expired, or already used.",
        )
    grant.code_hash = None
    grant.code_challenge = None
    grant.code_expires_at = None
    access_token = _issue(session, grant.id, "access", now + LINK_ACCESS_TOKEN_TTL)
    refresh_token = _issue(session, grant.id, "refresh", None)
    await session.commit()
    return _tokens(access_token, refresh_token)


async def refresh_link_grant(
    session: AsyncSession,
    *,
    client_id: str,
    client_secret: str | None = None,
    refresh_token: str,
) -> LinkTokens:
    """A new access token for a grant.

    A public client's refresh token rotates: the presented one stops working,
    presenting it again within ``LINK_REFRESH_RACE`` is refused as
    ``refresh_race``, and later reuse means it leaked, so the grant is
    revoked. A confidential client keeps the refresh token it presented.
    """
    app = await _authenticate_client(session, client_id, client_secret)
    now = datetime.now(tz=UTC)
    found = await _token_with_grant(session, refresh_token, lock=True)
    if (
        found is None
        or found[0].kind != "refresh"
        or found[1].app_id != client_id
        or found[1].revoked_at is not None
    ):
        raise LinkGrantError(
            "invalid_grant", "The refresh token is invalid or revoked."
        )
    token, grant = found
    if token.rotated_at is not None:
        if now - normalize_utc(token.rotated_at) <= LINK_REFRESH_RACE:
            raise LinkGrantError(
                "refresh_race",
                "This refresh token was just rotated by another request. Use "
                "the tokens that request received.",
            )
        await _revoke(session, grant, "reuse_detected")
        await session.commit()
        raise LinkGrantError(
            "invalid_grant", "The refresh token is invalid or revoked."
        )
    await _prune(session, grant.id, now)
    access_token = _issue(session, grant.id, "access", now + LINK_ACCESS_TOKEN_TTL)
    if app.client_secret_hash is None:
        token.rotated_at = now
        refresh_token = _issue(session, grant.id, "refresh", None)
    await session.commit()
    return _tokens(access_token, refresh_token)


async def exchange_link_token(
    session: AsyncSession,
    *,
    client_id: str,
    client_secret: str | None = None,
    subject_token: str,
    models: list[tuple[str, str | None]],
    expires_in: int,
    tags: dict[str, str],
) -> LinkChildToken:
    """Mint a child token from the grant's access token (RFC 8693)."""
    await _authenticate_client(session, client_id, client_secret)
    try:
        subject = await authenticate_link_token(session, subject_token)
    except LinkTokenRejectedError:
        subject = None
    if subject is None or subject.pins is not None or subject.app_id != client_id:
        raise LinkGrantError(
            "invalid_grant",
            "subject_token must be a live access token of this client's grant.",
        )
    now = datetime.now(tz=UTC)
    await _prune(session, subject.id, now)
    access_token = _issue(
        session,
        subject.id,
        "child",
        now + timedelta(seconds=expires_in),
        pins=[{"model": model, "thinking": thinking} for model, thinking in models],
        tags=tags or None,
    )
    await session.commit()
    return LinkChildToken(
        access_token=access_token, expires_in=expires_in, grant_id=subject.id
    )


async def link_grant_has_available_subscription(
    session: AsyncSession, *, grant_id: str, provider: SubscriptionOAuthProvider
) -> bool:
    """Whether any of the grant's subscriptions for the provider can serve now."""
    grant = await session.get(LinkGrant, grant_id)
    if grant is None or grant.revoked_at is not None:
        return False
    records = await live_user_subscriptions(
        session, user_id=grant.user_id, provider=provider
    )
    now = datetime.now(tz=UTC)
    granted = [record for record in records if record.id in grant.credential_ids]
    # A plan at the grant's budget cannot serve its retry either.
    over_budget = await link_grant_over_budget(
        session, grant_id=grant_id, credential_ids=[record.id for record in granted]
    )
    return any(
        record.id not in over_budget
        and (
            record.unavailable_until is None
            or normalize_utc(record.unavailable_until) <= now
        )
        for record in granted
    )


async def link_grant_over_budget(
    session: AsyncSession, *, grant_id: str, credential_ids: list[str]
) -> dict[str, datetime | None]:
    """Each of the plans at the grant's budget, and when it is back (None: unknown)."""
    grant = await session.get(LinkGrant, grant_id)
    budget = parse_budget(None if grant is None else grant.budget)
    if not budget:
        return {}
    standings = await link_budget_standings(
        session,
        grant_id=grant_id,
        budget=budget,
        credential_ids=credential_ids,
        now=datetime.now(tz=UTC),
    )
    over: dict[str, datetime | None] = {}
    for credential_id, plan in standings.items():
        at_cap, until = over_budget_until(plan)
        if at_cap:
            over[credential_id] = until
    return over


async def link_grant_budget_standings(
    session: AsyncSession, grant: LinkGrant
) -> dict[str, list[BudgetStanding]]:
    """Each of the grant's budget windows as it stands for each granted plan."""
    return await link_budget_standings(
        session,
        grant_id=grant.id,
        budget=parse_budget(grant.budget),
        credential_ids=list(grant.credential_ids),
        now=datetime.now(tz=UTC),
    )


async def set_link_grant_budget(
    session: AsyncSession,
    *,
    user_id: str,
    grant_id: str,
    budget: list[tuple[int, float]],
) -> bool:
    """Replace one of the user's live grants' budget; ``[]`` removes it.

    False when the user has no live grant by that id.
    """
    if not valid_budget(budget):
        raise LinkGrantError("invalid_request", "That budget is not valid.")
    grant = await session.get(LinkGrant, grant_id)
    if grant is None or grant.user_id != user_id or grant.revoked_at is not None:
        return False
    grant.budget = _budget_json(budget)
    await session.commit()
    return True


async def set_link_grant_history(
    session: AsyncSession, *, user_id: str, grant_id: str, save_history: bool
) -> bool:
    """Choose whether one of the user's live grants keeps its requests' content.

    False when the user has no live grant by that id.
    """
    grant = await session.get(LinkGrant, grant_id)
    if grant is None or grant.user_id != user_id or grant.revoked_at is not None:
        return False
    grant.save_history = save_history
    await session.commit()
    return True


async def remove_link_plan(
    session: AsyncSession, *, user_id: str, credential_id: str
) -> bool:
    """Forget one of the user's subscriptions or API keys.

    Every grant loses it, and a grant left with nothing is revoked. False when
    the user has none by that id.
    """
    record = await session.scalar(
        select(OrganizationCredential)
        .where(
            OrganizationCredential.id == credential_id,
            OrganizationCredential.scope == "user",
            OrganizationCredential.owner_user_id == user_id,
            OrganizationCredential.deleted_at.is_(None),
        )
        .with_for_update()
    )
    if record is None:
        return False
    now = datetime.now(tz=UTC)
    record.deleted_at = now
    record.updated_at = now
    record.updated_by_user_id = user_id
    for grant in await session.scalars(
        select(LinkGrant)
        .where(LinkGrant.user_id == user_id, LinkGrant.revoked_at.is_(None))
        .with_for_update()
    ):
        if credential_id not in grant.credential_ids:
            continue
        grant.credential_ids = [i for i in grant.credential_ids if i != credential_id]
        if not grant.credential_ids:
            await _revoke(session, grant, "user")
    await session.commit()
    return True


def _budget_json(budget: list[tuple[int, float]]) -> list[dict[str, float]] | None:
    return [
        {"window_minutes": minutes, "max_share": share}
        for minutes, share in sorted(budget)
    ] or None


async def authenticate_link_token(
    session: AsyncSession, token: str
) -> AuthenticatedLinkGrant | None:
    """The live grant an access or child token belongs to.

    None for a token that is not one, and when the grant's user no longer
    belongs to its organization. Raises ``LinkTokenRejectedError`` for an
    expired token and for a revoked grant's.
    """
    if not token.startswith(LINK_TOKEN_PREFIXES):
        return None
    found = await _token_with_grant(session, token)
    if found is None or found[0].kind == "refresh":
        return None
    record, grant = found
    if grant.revoked_at is not None:
        raise LinkTokenRejectedError(
            "grant_revoked",
            _REVOKED_MESSAGES.get(
                grant.revoked_by or "", "This Dari Link grant was revoked."
            )
            + " The user must link again.",
            revoked_by=grant.revoked_by,
            revoked_at=normalize_utc(grant.revoked_at),
        )
    if record.expires_at is None or normalize_utc(record.expires_at) <= datetime.now(
        tz=UTC
    ):
        raise LinkTokenRejectedError(
            "link_token_expired",
            "This Dari Link token expired. Refresh it and retry.",
        )
    organization = await session.get(Organization, grant.organization_id)
    if organization is None or organization.deleted_at is not None:
        return None
    member = await session.scalar(
        select(OrganizationMembership.user_id).where(
            OrganizationMembership.organization_id == grant.organization_id,
            OrganizationMembership.user_id == grant.user_id,
        )
    )
    if member is None:
        return None
    pins = (
        tuple((pin["model"] or "", pin.get("thinking")) for pin in record.pins or [])
        if record.kind == "child"
        else None
    )
    # A child token that names no model serves nothing.
    if pins is not None and not pins:
        return None
    return AuthenticatedLinkGrant(
        id=grant.id,
        app_id=grant.app_id,
        user_id=grant.user_id,
        organization_id=grant.organization_id,
        credential_ids=frozenset(grant.credential_ids),
        save_history=grant.save_history,
        pins=pins,
        tags=record.tags,
    )


async def link_grant_for_access_token(
    session: AsyncSession, token: str
) -> tuple[LinkGrant, LinkApp, list[OrganizationCredential]] | None:
    """The live grant an access token belongs to, its app, and its plans.

    None for an unknown token; raises ``LinkTokenRejectedError`` for a dead
    one and ``LinkGrantError("permission_denied")`` for a child token.
    """
    authenticated = await authenticate_link_token(session, token)
    if authenticated is None:
        return None
    if authenticated.pins is not None:
        raise LinkGrantError(
            "permission_denied", "A child token cannot read its grant."
        )
    grant = await session.get(LinkGrant, authenticated.id)
    app = None if grant is None else await session.get(LinkApp, grant.app_id)
    if grant is None or app is None:
        return None
    granted = set(grant.credential_ids)
    plans = [
        record
        for record in await user_link_plans(session, user_id=grant.user_id)
        if record.id in granted
    ]
    return grant, app, plans


# A request the provider or Dari failed; an aborted one is the client's choice.
LINK_FAILED_STATUSES = frozenset({"provider_error", "selector_error"})


@dataclass(slots=True)
class LinkUsageTotals:
    requests: int = 0
    # Requests the provider or Dari failed; they count in ``requests`` too.
    errors: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0

    def add(self, row: LinkUsage, status: str) -> None:
        self.requests += 1
        self.errors += status in LINK_FAILED_STATUSES
        self.input_tokens += row.input_tokens
        self.output_tokens += row.output_tokens
        self.cache_read_tokens += row.cache_read_tokens
        self.cache_write_tokens += row.cache_write_tokens


@dataclass(slots=True)
class LinkModelUsage(LinkUsageTotals):
    model: str = "unknown"
    thinking: str | None = None


@dataclass(slots=True)
class LinkTagUsage(LinkUsageTotals):
    value: str | None = None


@dataclass(frozen=True, slots=True)
class LinkUsageSummary:
    totals: LinkUsageTotals
    # One entry per model and thinking level, most requests first.
    by_model: list[LinkModelUsage]
    # With ``group_by_tag``: one entry per value of the tag, most requests first.
    by_tag: list[LinkTagUsage] | None = None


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
    )


async def link_usage(
    session: AsyncSession,
    token: str,
    *,
    tags: dict[str, str],
    since: datetime | None,
    until: datetime | None,
    group_by_tag: str | None = None,
    request_id: str | None = None,
) -> LinkUsageSummary | None:
    """What a grant's requests used, by any of its tokens, filtered by tags and time.

    With ``request_id`` (the gateway's ``X-Request-Id``), only that request.

    None for an unknown token; raises ``LinkTokenRejectedError`` for a dead
    one and ``LinkGrantError("permission_denied")`` for a child token.
    """
    authenticated = await authenticate_link_token(session, token)
    if authenticated is None:
        return None
    if authenticated.pins is not None:
        raise LinkGrantError(
            "permission_denied", "A child token cannot read its grant or its usage."
        )
    query = (
        select(LinkUsage, RoutingRequest.status)
        .join(RoutingRequest, RoutingRequest.id == LinkUsage.routing_request_id)
        .where(LinkUsage.grant_id == authenticated.id)
    )
    if request_id is not None:
        query = query.where(RoutingRequest.request_id == request_id)
    if since is not None:
        query = query.where(LinkUsage.received_at >= since)
    if until is not None:
        query = query.where(LinkUsage.received_at < until)
    totals = LinkUsageTotals()
    by_model: dict[tuple[str, str | None], LinkModelUsage] = {}
    by_tag: dict[str | None, LinkTagUsage] = {}
    for row, status in (await session.execute(query)).all():
        if any(row.tags.get(key) != value for key, value in tags.items()):
            continue
        totals.add(row, status)
        key = (row.model or "unknown", row.thinking)
        entry = by_model.setdefault(key, LinkModelUsage(model=key[0], thinking=key[1]))
        entry.add(row, status)
        if group_by_tag is not None:
            value = row.tags.get(group_by_tag)
            by_tag.setdefault(value, LinkTagUsage(value=value)).add(row, status)
    return LinkUsageSummary(
        totals=totals,
        by_model=sorted(
            by_model.values(), key=lambda entry: (-entry.requests, entry.model)
        ),
        by_tag=(
            None
            if group_by_tag is None
            else sorted(
                by_tag.values(), key=lambda entry: (-entry.requests, entry.value or "")
            )
        ),
    )


async def revoke_link_token(
    session: AsyncSession,
    *,
    client_id: str,
    client_secret: str | None = None,
    token: str,
) -> bool:
    """Revoke the client's grant any of its tokens names (RFC 7009).

    False when the token names no live grant of the client.
    """
    await _authenticate_client(session, client_id, client_secret)
    found = await _token_with_grant(session, token, lock=True)
    if found is None or found[1].app_id != client_id or found[1].revoked_at is not None:
        return False
    # A child token ends only itself: a sandbox holding one cannot end the grant.
    if found[0].kind == "child":
        await session.delete(found[0])
        await session.commit()
        return True
    await _revoke(session, found[1], "app")
    await session.commit()
    return True


async def list_link_grants(
    session: AsyncSession, *, user_id: str
) -> list[tuple[LinkGrant, LinkApp]]:
    """The user's grants that are not revoked, oldest first."""
    rows = await session.execute(
        select(LinkGrant, LinkApp)
        .join(LinkApp, LinkApp.id == LinkGrant.app_id)
        .where(LinkGrant.user_id == user_id, LinkGrant.revoked_at.is_(None))
        .order_by(LinkGrant.created_at.asc(), LinkGrant.id.asc())
    )
    return [(grant, app) for grant, app in rows.all()]


async def link_grant_usage_totals(
    session: AsyncSession, grant_ids: list[str]
) -> dict[str, LinkUsageTotals]:
    """What each grant's requests used so far, for the user who granted them."""
    if not grant_ids:
        return {}
    rows = await session.execute(
        select(
            LinkUsage.grant_id,
            func.count(),
            func.coalesce(func.sum(LinkUsage.input_tokens), 0),
            func.coalesce(func.sum(LinkUsage.output_tokens), 0),
            func.coalesce(func.sum(LinkUsage.cache_read_tokens), 0),
            func.coalesce(func.sum(LinkUsage.cache_write_tokens), 0),
        )
        .where(LinkUsage.grant_id.in_(grant_ids))
        .group_by(LinkUsage.grant_id)
    )
    return {
        grant_id: LinkUsageTotals(
            requests=requests,
            input_tokens=int(input_tokens),
            output_tokens=int(output_tokens),
            cache_read_tokens=int(cache_read),
            cache_write_tokens=int(cache_write),
        )
        for grant_id, requests, input_tokens, output_tokens, cache_read, cache_write in rows.all()
    }


async def revoke_link_grant(
    session: AsyncSession, *, user_id: str, grant_id: str
) -> bool:
    """Revoke one of the user's grants and its tokens; False when none is live."""
    grant = await session.get(LinkGrant, grant_id)
    if grant is None or grant.user_id != user_id or grant.revoked_at is not None:
        return False
    await _revoke(session, grant, "user")
    await session.commit()
    return True


_REVOKED_MESSAGES = {
    "user": "The user revoked this Dari Link grant.",
    "app": "The app revoked this Dari Link grant.",
    "reuse_detected": (
        "This Dari Link grant was revoked because a rotated refresh token was "
        "used again."
    ),
}


async def _authenticate_client(
    session: AsyncSession, client_id: str, client_secret: str | None
) -> LinkApp:
    """The app a client id names, once it has proven its secret when it has one.

    A confidential client must send its secret; a public one must not. A
    disabled app is refused.
    """
    app = await session.get(LinkApp, client_id)
    proven = (
        app is not None
        and app.disabled_at is None
        and (
            not client_secret
            if app.client_secret_hash is None
            else client_secret is not None
            and secrets.compare_digest(app.client_secret_hash, _hash(client_secret))
        )
    )
    if app is None or not proven:
        raise LinkGrantError(
            "invalid_client", "Unknown client, or a missing or wrong client secret."
        )
    return app


async def _token_with_grant(
    session: AsyncSession, token: str, *, lock: bool = False
) -> tuple[LinkToken, LinkGrant] | None:
    query = select(LinkToken).where(LinkToken.token_hash == _hash(token))
    record = await session.scalar(query.with_for_update() if lock else query)
    if record is None:
        return None
    grant = await session.get(LinkGrant, record.grant_id)
    return None if grant is None else (record, grant)


async def _revoke(session: AsyncSession, grant: LinkGrant, by: LinkRevoker) -> None:
    """End a grant: its code and refresh tokens go; the rest stop working."""
    grant.revoked_at = datetime.now(tz=UTC)
    grant.revoked_by = by
    grant.code_hash = None
    await session.execute(
        delete(LinkToken).where(
            LinkToken.grant_id == grant.id, LinkToken.kind == "refresh"
        )
    )


async def _prune(session: AsyncSession, grant_id: str, now: datetime) -> None:
    # Rotated refresh tokens stay while the grant lives (revoking it deletes
    # them): presenting one again is how a stolen refresh token is caught.
    stale = now - _TOKEN_RETENTION
    await session.execute(
        delete(LinkToken).where(
            LinkToken.grant_id == grant_id,
            or_(
                LinkToken.expires_at < stale,
                and_(LinkToken.rotated_at < stale, LinkToken.kind != "refresh"),
            ),
        )
    )


def _issue(
    session: AsyncSession,
    grant_id: str,
    kind: Literal["access", "refresh", "child"],
    expires_at: datetime | None,
    *,
    pins: list[dict[str, str | None]] | None = None,
    tags: dict[str, str] | None = None,
) -> str:
    token = _secret(
        {
            "access": LINK_ACCESS_TOKEN_PREFIX,
            "child": LINK_CHILD_TOKEN_PREFIX,
            "refresh": _REFRESH_TOKEN_PREFIX,
        }[kind]
    )
    session.add(
        LinkToken(
            token_hash=_hash(token),
            grant_id=grant_id,
            kind=kind,
            expires_at=expires_at,
            pins=pins,
            tags=tags,
        )
    )
    return token


def _tokens(access_token: str, refresh_token: str) -> LinkTokens:
    return LinkTokens(
        access_token=access_token,
        refresh_token=refresh_token,
        expires_in=int(LINK_ACCESS_TOKEN_TTL.total_seconds()),
    )


def _secret(prefix: str) -> str:
    return f"{prefix}{secrets.token_urlsafe(32)}"


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()
