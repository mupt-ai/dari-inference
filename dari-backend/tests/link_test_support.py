"""Dari Link apps and grants for tests of the control plane's resolve.

Link's storage is the routing service's; these helpers write the rows it
would, so resolve tests have a live grant to use.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.application.link import store_link_app
from agent_host.db import LinkApp, LinkGrant, Organization
from agent_host.domain import generate_prefixed_id

REDIRECT_URI = "https://notes.example/callback"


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


async def grant(
    session: AsyncSession, *, user_id: str, client_id: str, credential_ids: list[str]
) -> str:
    """A new approved grant in the user's personal organization; its id."""
    organization_id = await session.scalar(
        select(Organization.id).where(Organization.personal_owner_user_id == user_id)
    )
    assert organization_id is not None
    row = LinkGrant(
        id=generate_prefixed_id("lgr"),
        app_id=client_id,
        user_id=user_id,
        organization_id=organization_id,
        credential_ids=list(credential_ids),
        created_at=datetime.now(tz=UTC),
        save_history=False,
    )
    session.add(row)
    await session.commit()
    return row.id
