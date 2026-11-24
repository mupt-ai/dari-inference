"""Execution-layer resolution of organization-scoped credentials."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
import hashlib

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.application import (
    CredentialCipher,
    OrganizationCredentialNotFoundError,
    SubscriptionOAuthClient,
    deserialize_subscription_oauth_credential,
    serialize_subscription_oauth_credential,
)
from agent_host.contracts import (
    SubscriptionOAuthCredential,
)
from agent_host.db import OrganizationCredential


class OrganizationCredentialResolver:
    """Resolve encrypted organization credentials for runtime use."""

    def __init__(
        self,
        *,
        cipher: CredentialCipher,
        oauth_client: SubscriptionOAuthClient | None = None,
    ) -> None:
        self._cipher = cipher
        self._oauth_client = oauth_client

    async def subscription_access(
        self,
        session: AsyncSession,
        record: OrganizationCredential,
    ) -> tuple[str, str | None]:
        """A fresh access token and provider account id for one subscription."""
        plaintext = await self._cipher.decrypt(
            record.ciphertext,
            key_name=record.kms_key_name,
        )
        account_id = self._oauth_credential(record, plaintext).account_id
        token = await self._resolved_value(session, record, plaintext)
        await session.flush()
        return token, account_id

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
        # Refreshed tokens carry the current plan and renewal date.
        locked_record.safe_metadata = {
            **locked_record.safe_metadata,
            **refreshed.safe_metadata(),
        }
        # Callers own the transaction: flush only.
        await session.flush()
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
