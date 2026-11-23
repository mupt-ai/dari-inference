"""Dari Link grants and tokens for tests of the control plane's side of Link.

Consent and the token protocol are the gateway's; these helpers only store
grants and tokens through the same storage steps the gateway calls, so resolve
and usage tests have a live grant to use.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
import hashlib
import secrets
from typing import Literal

from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.application.link import (
    LinkTokenIssue,
    issue_link_tokens,
    redeem_link_code,
    save_link_grant,
    store_link_app,
)
from agent_host.db import LinkApp
from agent_host.domain import generate_prefixed_id

REDIRECT_URI = "https://notes.example/callback"
CHALLENGE = "c" * 43
_PREFIXES = {"access": "dlk_at_", "refresh": "dlk_rt_", "child": "dlk_ct_"}


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


async def app(
    session: AsyncSession,
    *,
    organization_id: str | None = None,
    user_id: str | None = None,
    name: str = "Notes",
    client_secret_hash: str | None = None,
) -> LinkApp:
    """An app as the gateway registers it."""
    return await store_link_app(
        session,
        client_id=generate_prefixed_id("lnk"),
        name=name,
        redirect_uris=[REDIRECT_URI],
        client_secret_hash=client_secret_hash,
        organization_id=organization_id,
        user_id=user_id,
    )


async def approve(
    session: AsyncSession,
    *,
    user_id: str,
    client_id: str,
    credential_ids: list[str],
    grant_id: str | None = None,
    budget: list[tuple[int, int]] | None = None,
) -> tuple[str | None, str]:
    """Store an approval as the gateway's consent does: the grant and its code."""
    code = f"dlk_code_{secrets.token_urlsafe(16)}"
    now = datetime.now(tz=UTC)
    saved = await save_link_grant(
        session,
        grant_id=grant_id,
        user_id=user_id,
        client_id=client_id,
        redirect_uri=REDIRECT_URI,
        code_hash=token_hash(code),
        code_challenge=CHALLENGE,
        code_expires_at=now + timedelta(minutes=10),
        credential_ids=credential_ids,
        budget=budget or [],
        limits=[],
        now=now,
    )
    return saved, code


async def grant(
    session: AsyncSession, *, user_id: str, client_id: str, credential_ids: list[str]
) -> str:
    """A new approved grant's id."""
    grant_id, _ = await approve(
        session, user_id=user_id, client_id=client_id, credential_ids=credential_ids
    )
    assert grant_id is not None
    return grant_id


async def redeem(
    session: AsyncSession, *, client_id: str, code: str, now: datetime | None = None
) -> str | None:
    """The grant a code names, redeemed as the gateway would."""
    return await redeem_link_code(
        session,
        code_hash=token_hash(code),
        client_id=client_id,
        redirect_uri=REDIRECT_URI,
        code_challenge=CHALLENGE,
        tokens=[
            LinkTokenIssue(
                token_hash=token_hash(secrets.token_urlsafe(16)),
                kind="refresh",
                expires_at=None,
            )
        ],
        now=now or datetime.now(tz=UTC),
    )


async def issue(
    session: AsyncSession,
    grant_id: str,
    kind: Literal["access", "refresh", "child"] = "access",
    *,
    expires_in: timedelta | None = timedelta(hours=1),
    pins: list[dict[str, str | None]] | None = None,
    tags: dict[str, str] | None = None,
) -> str:
    """A new token of the grant, stored by its hash."""
    token = f"{_PREFIXES[kind]}{secrets.token_urlsafe(16)}"
    now = datetime.now(tz=UTC)
    result = await issue_link_tokens(
        session,
        grant_id=grant_id,
        tokens=[
            LinkTokenIssue(
                token_hash=token_hash(token),
                kind=kind,
                expires_at=None if expires_in is None else now + expires_in,
                pins=pins,
                tags=tags,
            )
        ],
        rotate=None,
        now=now,
        forget_before=now - timedelta(days=1),
    )
    assert result == "ok"
    return token
