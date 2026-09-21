"""Execution-layer resolution of organization-scoped credentials."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
import hashlib

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agent_host.application import (
    CredentialCipher,
    OrganizationCredentialNotFoundError,
    SubscriptionOAuthClient,
    deserialize_subscription_oauth_credential,
    normalize_environment_variable_name,
    serialize_subscription_oauth_credential,
)
from agent_host.contracts import (
    ResolvedOrganizationCredential,
    SubscriptionOAuthCredential,
    SubscriptionOAuthProvider,
)
from agent_host.db import OrganizationCredential


class OrganizationCredentialResolver:
    """Resolve encrypted organization credentials for runtime use."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        cipher: CredentialCipher,
        oauth_client: SubscriptionOAuthClient | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._cipher = cipher
        self._oauth_client = oauth_client

    async def resolve_one(
        self,
        organization_id: str,
        name: str,
        *,
        touch_last_used: bool = True,
    ) -> ResolvedOrganizationCredential:
        """Resolve one org credential by name."""
        resolved = await self.resolve_many(
            organization_id,
            [name],
            touch_last_used=touch_last_used,
        )
        normalized_name = normalize_environment_variable_name(name)
        return resolved[normalized_name]

    async def resolve_many(
        self,
        organization_id: str,
        names: Sequence[str],
        *,
        touch_last_used: bool = True,
    ) -> dict[str, ResolvedOrganizationCredential]:
        """Resolve many org credentials, touching last-used only after full success."""
        normalized_names = [normalize_environment_variable_name(name) for name in names]
        unique_names = list(dict.fromkeys(normalized_names))
        if not unique_names:
            return {}

        async with self._session_factory() as session:
            result = await session.execute(
                select(OrganizationCredential).where(
                    OrganizationCredential.scope == "organization",
                    OrganizationCredential.organization_id == organization_id,
                    OrganizationCredential.name.in_(unique_names),
                    OrganizationCredential.deleted_at.is_(None),
                )
            )
            records = {record.name: record for record in result.scalars()}
            missing = [name for name in unique_names if name not in records]
            if missing:
                raise OrganizationCredentialNotFoundError(
                    "Missing credentials for this organization: " + ", ".join(missing)
                )

            resolved: dict[str, ResolvedOrganizationCredential] = {}
            for name in unique_names:
                record = records[name]
                plaintext = await self._cipher.decrypt(
                    record.ciphertext,
                    key_name=record.kms_key_name,
                )
                value = await self._resolved_value(session, record, plaintext)
                resolved[name] = ResolvedOrganizationCredential(
                    name=name,
                    value=value,
                    provider=record.provider,
                    auth_scheme=record.auth_scheme,
                    credential_kind=record.credential_kind,
                    credential_scope="organization",
                    owner_user_id=None,
                    oauth_provider=(
                        SubscriptionOAuthProvider(record.oauth_provider)
                        if record.oauth_provider is not None
                        else None
                    ),
                )

            if touch_last_used:
                now = datetime.now(tz=UTC)
                for name in unique_names:
                    records[name].last_used_at = now
            if touch_last_used or session.dirty:
                await session.commit()

        return resolved

    async def resolve_by_id(
        self,
        organization_id: str,
        credential_id: str,
        *,
        touch_last_used: bool = True,
    ) -> ResolvedOrganizationCredential:
        """Resolve one org credential by its stable ID."""
        async with self._session_factory() as session:
            record = await session.scalar(
                select(OrganizationCredential).where(
                    OrganizationCredential.scope == "organization",
                    OrganizationCredential.organization_id == organization_id,
                    OrganizationCredential.id == credential_id,
                    OrganizationCredential.deleted_at.is_(None),
                )
            )
            if record is None:
                raise OrganizationCredentialNotFoundError(
                    "Selected credential is unavailable for this organization."
                )
            plaintext = await self._cipher.decrypt(
                record.ciphertext,
                key_name=record.kms_key_name,
            )
            value = await self._resolved_value(session, record, plaintext)
            if touch_last_used:
                record.last_used_at = datetime.now(tz=UTC)
            if touch_last_used or session.dirty:
                await session.commit()
            return ResolvedOrganizationCredential(
                name=record.name,
                value=value,
                provider=record.provider,
                auth_scheme=record.auth_scheme,
                credential_kind=record.credential_kind,
                credential_scope="organization",
                owner_user_id=None,
                oauth_provider=(
                    SubscriptionOAuthProvider(record.oauth_provider)
                    if record.oauth_provider is not None
                    else None
                ),
            )

    async def resolve_user_oauth(
        self,
        user_id: str,
        provider: SubscriptionOAuthProvider,
        *,
        touch_last_used: bool = True,
    ) -> ResolvedOrganizationCredential:
        """Resolve one global user-owned subscription credential."""
        async with self._session_factory() as session:
            record = await session.scalar(
                select(OrganizationCredential).where(
                    OrganizationCredential.scope == "user",
                    OrganizationCredential.owner_user_id == user_id,
                    OrganizationCredential.credential_kind == "oauth",
                    OrganizationCredential.oauth_provider == provider.value,
                    OrganizationCredential.deleted_at.is_(None),
                )
            )
            if record is None:
                raise OrganizationCredentialNotFoundError(
                    f"No connected {provider.value} subscription credential is available for this user."
                )
            unavailable_until = _active_unavailable_until(record)
            if unavailable_until is not None:
                # An exhausted plan is not worth a token refresh or a
                # last-used stamp; the caller routes around it.
                return ResolvedOrganizationCredential(
                    name=record.name,
                    value="",
                    provider=record.provider,
                    auth_scheme=record.auth_scheme,
                    credential_kind="oauth",
                    credential_scope="user",
                    owner_user_id=user_id,
                    oauth_provider=provider,
                    unavailable_until=unavailable_until,
                )
            plaintext = await self._cipher.decrypt(
                record.ciphertext,
                key_name=record.kms_key_name,
            )
            value = await self._resolved_value(session, record, plaintext)
            if touch_last_used:
                record.last_used_at = datetime.now(tz=UTC)
            if touch_last_used or session.dirty:
                await session.commit()
            return ResolvedOrganizationCredential(
                name=record.name,
                value=value,
                provider=record.provider,
                auth_scheme=record.auth_scheme,
                credential_kind="oauth",
                credential_scope="user",
                owner_user_id=user_id,
                oauth_provider=provider,
            )

    async def _resolved_value(
        self,
        session: AsyncSession,
        record: OrganizationCredential,
        plaintext: str,
    ) -> str:
        if record.credential_kind != "oauth":
            return plaintext
        if self._oauth_client is None:
            raise RuntimeError("Subscription OAuth token refresh is not configured.")
        credential = self._oauth_credential(record, plaintext)
        refresh_before = datetime.now(tz=UTC) + timedelta(minutes=5)
        if credential.expires_at > refresh_before:
            return credential.access_token

        locked_record = await session.scalar(
            select(OrganizationCredential)
            .where(
                OrganizationCredential.id == record.id,
                OrganizationCredential.organization_id == record.organization_id,
                OrganizationCredential.deleted_at.is_(None),
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if locked_record is None:
            if record.scope == "user":
                raise OrganizationCredentialNotFoundError(
                    "Connected subscription credential is unavailable for this user."
                )
            raise OrganizationCredentialNotFoundError(
                "Selected credential is unavailable for this organization."
            )
        locked_plaintext = await self._cipher.decrypt(
            locked_record.ciphertext,
            key_name=locked_record.kms_key_name,
        )
        if locked_record.credential_kind != "oauth":
            return locked_plaintext
        credential = self._oauth_credential(locked_record, locked_plaintext)
        refresh_before = datetime.now(tz=UTC) + timedelta(minutes=5)
        if credential.expires_at > refresh_before:
            return credential.access_token

        refreshed = await self._oauth_client.refresh(credential)
        if refreshed.provider != credential.provider:
            raise RuntimeError(
                "Subscription OAuth provider returned a mismatched credential."
            )
        serialized = serialize_subscription_oauth_credential(refreshed)
        locked_record.ciphertext = await self._cipher.encrypt(serialized)
        locked_record.kms_key_name = self._cipher.key_name
        locked_record.value_fingerprint = hashlib.sha256(
            refreshed.access_token.encode("utf-8")
        ).hexdigest()
        locked_record.updated_at = datetime.now(tz=UTC)
        return refreshed.access_token

    @staticmethod
    def _oauth_credential(
        record: OrganizationCredential,
        plaintext: str,
    ) -> SubscriptionOAuthCredential:
        credential = deserialize_subscription_oauth_credential(plaintext)
        if record.oauth_provider != credential.provider.value:
            raise ValueError(
                "Stored subscription credential provider does not match its metadata."
            )
        return credential


def _active_unavailable_until(record: OrganizationCredential) -> datetime | None:
    until = record.unavailable_until
    if until is None:
        return None
    if until.tzinfo is None:
        until = until.replace(tzinfo=UTC)
    return until if until > datetime.now(tz=UTC) else None
