"""Routing API key lifecycle and authentication."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
import hashlib
import secrets

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.contracts.helpers.datetimes import normalize_utc
from agent_host.db import RoutingApiKey, User
from agent_host.domain import generate_prefixed_id
from app.auth import VerifiedSupabaseUser

_KEY_PREFIX_LENGTH = 24


@dataclass(frozen=True, slots=True)
class RoutingAuthContext:
    """Resolved auth context for one presented routing API key."""

    user_id: str
    api_key_id: str


@dataclass(frozen=True, slots=True)
class RoutingApiKeySummary:
    """Non-secret routing API key metadata."""

    id: str
    label: str
    key_prefix: str
    created_at: datetime
    last_used_at: datetime | None = None
    revoked_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class IssuedRoutingApiKey:
    """Secret-bearing routing API key issuance result."""

    api_key: str
    metadata: RoutingApiKeySummary


class RoutingApiKeyService:
    """Own routing users and API keys."""

    async def ensure_user(
        self,
        session: AsyncSession,
        verified_user: VerifiedSupabaseUser,
    ) -> User:
        """Upsert the shared platform user without bootstrapping organizations."""
        email = _normalize_email(verified_user.email)
        result = await session.execute(
            select(User).where(User.supabase_user_id == verified_user.subject)
        )
        user = result.scalar_one_or_none()
        if user is not None:
            user.display_name = verified_user.display_name
            if user.email != email and not await _email_belongs_to_other_user(
                session,
                email=email,
                user_id=user.id,
            ):
                user.email = email
            await session.commit()
            return user

        result = await session.execute(select(User).where(User.email == email))
        user = result.scalar_one_or_none()
        if user is not None:
            raise ValueError("Email is already linked to another Dari user.")

        user = User(
            id=generate_prefixed_id("usr"),
            supabase_user_id=verified_user.subject,
            email=email,
            display_name=verified_user.display_name,
        )
        session.add(user)
        await session.commit()
        return user

    async def list_api_keys(
        self,
        session: AsyncSession,
        user_id: str,
    ) -> list[RoutingApiKeySummary]:
        """List routing API keys for one routing user."""
        result = await session.execute(
            select(RoutingApiKey)
            .where(RoutingApiKey.user_id == user_id)
            .order_by(RoutingApiKey.created_at.desc(), RoutingApiKey.id.desc())
        )
        return [self._build_summary(record) for record in result.scalars()]

    async def create_api_key(
        self,
        session: AsyncSession,
        user_id: str,
        *,
        label: str,
    ) -> IssuedRoutingApiKey:
        """Create a new routing API key and return the plaintext once."""
        normalized_label = label.strip()
        if not normalized_label:
            raise ValueError("API key label must be non-empty.")
        plaintext_key = f"dari_router_{secrets.token_urlsafe(32)}"
        record = RoutingApiKey(
            id=generate_prefixed_id("rkey"),
            user_id=user_id,
            label=normalized_label,
            key_prefix=plaintext_key[:_KEY_PREFIX_LENGTH],
            key_hash=_hash_key(plaintext_key),
        )
        session.add(record)
        await session.commit()
        return IssuedRoutingApiKey(
            api_key=plaintext_key,
            metadata=self._build_summary(record),
        )

    async def revoke_api_key(
        self,
        session: AsyncSession,
        user_id: str,
        api_key_id: str,
    ) -> RoutingApiKeySummary | None:
        """Revoke one routing API key owned by the user."""
        record = await session.get(RoutingApiKey, api_key_id)
        if record is None or record.user_id != user_id:
            return None
        if record.revoked_at is None:
            record.revoked_at = datetime.now(tz=UTC)
            await session.commit()
        return self._build_summary(record)

    async def authenticate_api_key(
        self,
        session: AsyncSession,
        *,
        plaintext_key: str,
    ) -> RoutingAuthContext | None:
        """Resolve and mark usage for one presented routing API key."""
        result = await session.execute(
            select(RoutingApiKey).where(
                RoutingApiKey.key_hash == _hash_key(plaintext_key)
            )
        )
        record = result.scalar_one_or_none()
        if record is None or record.revoked_at is not None:
            return None
        record.last_used_at = datetime.now(tz=UTC)
        await session.commit()
        return RoutingAuthContext(user_id=record.user_id, api_key_id=record.id)

    @staticmethod
    def _build_summary(record: RoutingApiKey) -> RoutingApiKeySummary:
        return RoutingApiKeySummary(
            id=record.id,
            label=record.label,
            key_prefix=record.key_prefix,
            created_at=normalize_utc(record.created_at),
            last_used_at=normalize_utc(record.last_used_at),
            revoked_at=normalize_utc(record.revoked_at),
        )


def _hash_key(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _normalize_email(value: str) -> str:
    normalized = value.strip().lower()
    if not normalized:
        raise ValueError("Email must be non-empty.")
    return normalized


async def _email_belongs_to_other_user(
    session: AsyncSession,
    *,
    email: str,
    user_id: str,
) -> bool:
    result = await session.execute(
        select(User.id).where(User.email == email, User.id != user_id)
    )
    return result.scalar_one_or_none() is not None
