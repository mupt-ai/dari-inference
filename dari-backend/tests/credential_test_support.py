"""Test doubles for organization credentials."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.contracts import SubscriptionOAuthProvider
from agent_host.db import OrganizationCredential


async def store_subscription(
    session: AsyncSession,
    *,
    user_id: str,
    provider: SubscriptionOAuthProvider,
    name: str,
    credential_id: str | None = None,
) -> OrganizationCredential:
    """A subscription row as hosted Dari stored one before it stopped holding plans."""
    now = datetime.now(tz=UTC)
    record = OrganizationCredential(
        id=credential_id or f"cred_{name.lower()}",
        organization_id=None,
        owner_user_id=user_id,
        scope="user",
        name=name,
        credential_kind="oauth",
        oauth_provider=provider.value,
        ciphertext="sealed",
        kms_key_name="test",
        value_fingerprint="fingerprint",
        safe_metadata={},
        created_by_user_id=user_id,
        updated_by_user_id=user_id,
        created_at=now,
        updated_at=now,
    )
    session.add(record)
    await session.commit()
    return record


class StaticProviderKeyChecker:
    """Reject exactly the given keys and record every key checked."""

    def __init__(self, rejected: frozenset[str] = frozenset()) -> None:
        self.rejected = rejected
        self.checked: list[tuple[str, str]] = []

    async def rejects(self, *, provider: str, key: str) -> bool:
        self.checked.append((provider, key))
        return key in self.rejected
