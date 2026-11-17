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
    activate_user_subscription,
    active_model_holds,
    active_user_subscription,
    deserialize_subscription_oauth_credential,
    live_user_subscriptions,
    serialize_subscription_oauth_credential,
)
from agent_host.contracts import (
    ResolvedOrganizationCredential,
    SubscriptionOAuthCredential,
    SubscriptionOAuthProvider,
)
from agent_host.db import OrganizationCredential

CREDENTIAL_LAST_USED_REFRESH_INTERVAL = timedelta(minutes=5)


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

    async def resolve_by_id(
        self,
        session: AsyncSession,
        organization_id: str,
        credential_id: str,
        *,
        touch_last_used: bool = True,
    ) -> ResolvedOrganizationCredential:
        """Resolve using the caller's session, never a nested pool checkout."""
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
            _touch_last_used(record)
        # The caller owns commit/rollback, including refreshed token persistence.
        await session.flush()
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
        session: AsyncSession,
        user_id: str,
        provider: SubscriptionOAuthProvider,
        *,
        touch_last_used: bool = True,
        credential_ids: frozenset[str] | None = None,
        model: str | None = None,
    ) -> ResolvedOrganizationCredential:
        """Resolve the user's active subscription for a provider.

        The active subscription stays in use until it is held; then the next
        one in connection order becomes active. When every subscription is
        held, the result carries no value and the earliest reset.

        `credential_ids` limits the choice to those subscriptions, as for a
        Dari Link grant, without moving the user's own active subscription.
        `model` skips plans holding that model without changing the active plan
        for other models.
        """
        records = await live_user_subscriptions(
            session, user_id=user_id, provider=provider
        )
        if credential_ids is not None:
            records = [record for record in records if record.id in credential_ids]
        if not records:
            raise OrganizationCredentialNotFoundError(
                f"No connected {provider.value} subscription credential is available for this user."
            )
        record = (
            activate_user_subscription(records)
            if credential_ids is None and model is None
            else active_user_subscription(records, model=model)
        )
        if record is None:
            # An exhausted plan needs neither refresh nor a last-used stamp.
            unavailable_until = min(
                until
                for record in records
                for until in (
                    _active_unavailable_until(record),
                    *(
                        hold.unavailable_until
                        for hold in active_model_holds(record)
                        if hold.model == model
                    ),
                )
                if until is not None
            )
            return ResolvedOrganizationCredential(
                name=records[0].name,
                value="",
                provider=records[0].provider,
                auth_scheme=records[0].auth_scheme,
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
            _touch_last_used(record)
        # Do not commit unrelated caller work merely because a token refreshed.
        await session.flush()
        return ResolvedOrganizationCredential(
            name=record.name,
            value=value,
            provider=record.provider,
            auth_scheme=record.auth_scheme,
            credential_kind="oauth",
            credential_scope="user",
            owner_user_id=user_id,
            oauth_provider=provider,
            credential_id=record.id,
            held_models=frozenset(hold.model for hold in active_model_holds(record)),
        )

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
        # The provider may invalidate the old rotating refresh token immediately.
        # The read-only resolve route supplies a transaction-owner callback so
        # persistence happens BEFORE any subsequent router queries can fail.
        # Other callers retain full transaction ownership (flush only).
        await session.flush()
        commit_refresh = session.info.get("organization_credential_refresh_commit")
        if commit_refresh is not None:
            await commit_refresh()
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


def _touch_last_used(record: OrganizationCredential) -> None:
    # A write/row lock on every resolve serializes parallel requests for one key.
    now = datetime.now(tz=UTC)
    last_used = record.last_used_at
    if last_used is not None and last_used.tzinfo is None:
        last_used = last_used.replace(tzinfo=UTC)
    if last_used is None or last_used < now - CREDENTIAL_LAST_USED_REFRESH_INTERVAL:
        record.last_used_at = now


def _active_unavailable_until(record: OrganizationCredential) -> datetime | None:
    until = record.unavailable_until
    if until is None:
        return None
    if until.tzinfo is None:
        until = until.replace(tzinfo=UTC)
    return until if until > datetime.now(tz=UTC) else None
