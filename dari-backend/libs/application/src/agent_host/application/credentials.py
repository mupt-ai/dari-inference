"""Application services for organization credential management."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
import hashlib
import json
import re
from typing import Protocol

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.contracts import (
    CredentialAuthScheme,
    CreateProviderCredentialRequest,
    OrganizationCredentialSummary,
    SubscriptionModelHold,
    SubscriptionOAuthCredential,
    SubscriptionOAuthProvider,
    SubscriptionUsage,
    SubscriptionUsageWindow,
    UpsertOrganizationCredentialResult,
    UpdateProviderCredentialRequest,
)
from agent_host.contracts.credentials import (
    FIVE_HOUR_MINUTES,
    MONTH_MINUTES,
    WEEK_MINUTES,
)
from agent_host.contracts.helpers.datetimes import normalize_utc
from agent_host.contracts.environment_variables import (
    normalize_environment_variable_name as _normalize_environment_variable_name,
)
from agent_host.db import (
    ModelRouter,
    ModelRouterProviderCredentialBinding,
    OrganizationCredential,
)
from agent_host.db import RoutingModelCatalogEntry as RoutingModelCatalogRecord
from agent_host.domain import OrganizationRole, generate_prefixed_id

from .errors import OrganizationCredentialNotFoundError
from .organizations import _require_admin_membership, _require_membership
from .routing_credentials import (
    AWS_AUTH_SCHEMES,
    AZURE_API_KEY_SCHEME,
    normalize_aws_assume_role_auth,
    normalize_azure_api_key_auth,
)
from .routing_model_catalog import catalog_document, normalize_provider_name
from .routing_model_catalog.providers import endpoint_from_credential

_PROVIDER_AUTH_SCHEMES = frozenset({"api_key", AZURE_API_KEY_SCHEME, *AWS_AUTH_SCHEMES})


def _value_fingerprint(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


class CredentialCipher(Protocol):
    """Encrypt and decrypt persisted credential values."""

    @property
    def key_name(self) -> str: ...

    async def encrypt(self, plaintext: str) -> str: ...

    async def decrypt(self, ciphertext: str, *, key_name: str) -> str: ...


class ProviderKeyChecker(Protocol):
    """Ask a model provider whether it accepts an API key."""

    async def rejects(self, *, provider: str, key: str) -> bool: ...


@dataclass(frozen=True, slots=True)
class AcceptedUserApiKey:
    """A user's provider API key that its provider accepted."""

    provider: str
    value: str


class OrganizationCredentialService:
    """Store and manage encrypted organization credentials."""

    def __init__(
        self, *, cipher: CredentialCipher, key_checker: ProviderKeyChecker
    ) -> None:
        self._cipher = cipher
        self._key_checker = key_checker

    async def _require_accepted_key(
        self, *, provider: str, auth_scheme: str, value: str
    ) -> None:
        # Only plain API keys are checked; AWS and Azure credentials are not.
        if auth_scheme == "api_key" and await self._key_checker.rejects(
            provider=provider, key=value
        ):
            raise ValueError(
                f"{provider} rejected this API key. Check the key and try again."
            )

    async def list_credentials(
        self,
        session: AsyncSession,
        organization_id: str,
        *,
        user_id: str,
    ) -> list[OrganizationCredentialSummary]:
        """List the caller's OAuth credentials and manageable org credentials."""
        _organization, membership = await _require_membership(
            session,
            organization_id=organization_id,
            user_id=user_id,
        )
        visible_scope = (
            or_(
                OrganizationCredential.owner_user_id == user_id,
                OrganizationCredential.organization_id == organization_id,
            )
            if membership.role in {OrganizationRole.OWNER, OrganizationRole.ADMIN}
            else OrganizationCredential.owner_user_id == user_id
        )
        result = await session.execute(
            select(OrganizationCredential)
            .where(
                visible_scope,
                OrganizationCredential.deleted_at.is_(None),
            )
            .order_by(
                OrganizationCredential.scope.asc(),
                OrganizationCredential.name.asc(),
                OrganizationCredential.id.asc(),
            )
        )
        records = list(result.scalars())
        active_ids = {
            active.id
            for provider in SubscriptionOAuthProvider
            if (
                active := active_user_subscription(
                    [
                        record
                        for record in records
                        if record.scope == "user"
                        and record.owner_user_id == user_id
                        and record.oauth_provider == provider.value
                    ]
                )
            )
            is not None
        }
        return [
            self._build_summary(record, active=record.id in active_ids)
            for record in records
        ]

    async def create_provider_credential(
        self,
        session: AsyncSession,
        organization_id: str,
        request: CreateProviderCredentialRequest,
        *,
        user_id: str,
    ) -> OrganizationCredentialSummary:
        """Create one provider-typed encrypted credential."""
        await _require_admin_membership(
            session,
            organization_id=organization_id,
            user_id=user_id,
        )
        label, provider, safe_metadata = _normalize_provider_credential_request(
            label=request.label,
            provider=request.provider,
            auth_scheme=request.auth_scheme,
            value=request.value,
        )
        await self._require_accepted_key(
            provider=provider, auth_scheme=request.auth_scheme, value=request.value
        )
        now = datetime.now(tz=UTC)
        credential_id = generate_prefixed_id("cred")
        ciphertext = await self._cipher.encrypt(request.value)
        record = OrganizationCredential(
            id=credential_id,
            organization_id=organization_id,
            owner_user_id=None,
            scope="organization",
            name=_provider_credential_name(provider, credential_id),
            label=label,
            provider=provider,
            auth_scheme=request.auth_scheme,
            safe_metadata=safe_metadata,
            payload_version=1,
            migration_key=None,
            credential_kind="secret",
            oauth_provider=None,
            ciphertext=ciphertext,
            kms_key_name=self._cipher.key_name,
            value_fingerprint=_value_fingerprint(request.value),
            created_by_user_id=user_id,
            updated_by_user_id=user_id,
            created_at=now,
            updated_at=now,
            last_used_at=None,
            deleted_at=None,
        )
        session.add(record)
        await session.commit()
        return self._build_summary(record)

    async def accept_user_api_key(
        self, *, provider: str, api_key: str
    ) -> AcceptedUserApiKey:
        """A provider API key once its provider accepts it; raises ValueError
        for a key it refuses."""
        provider = normalize_provider_name(provider)
        value = api_key.strip()
        if not value:
            raise ValueError("The API key must be non-empty.")
        await self._require_accepted_key(
            provider=provider, auth_scheme="api_key", value=value
        )
        return AcceptedUserApiKey(provider=provider, value=value)

    async def add_user_api_key(
        self,
        session: AsyncSession,
        *,
        user_id: str,
        key: AcceptedUserApiKey,
    ) -> OrganizationCredential:
        """Save one of the user's own provider API keys, once accepted.

        The key is the user's alone, like their subscriptions: it serves only
        the Dari Link grants they give it to.
        """
        provider, value = key.provider, key.value
        now = datetime.now(tz=UTC)
        credential_id = generate_prefixed_id("cred")
        record = OrganizationCredential(
            id=credential_id,
            organization_id=None,
            owner_user_id=user_id,
            scope="user",
            name=_provider_credential_name(provider, credential_id),
            label=f"Key ending {value[-4:]}",
            provider=provider,
            auth_scheme="api_key",
            safe_metadata={},
            payload_version=1,
            migration_key=None,
            credential_kind="secret",
            oauth_provider=None,
            ciphertext=await self._cipher.encrypt(value),
            kms_key_name=self._cipher.key_name,
            value_fingerprint=_value_fingerprint(value),
            created_by_user_id=user_id,
            updated_by_user_id=user_id,
            created_at=now,
            updated_at=now,
            last_used_at=None,
            deleted_at=None,
        )
        session.add(record)
        await session.commit()
        return record

    async def update_provider_credential(
        self,
        session: AsyncSession,
        organization_id: str,
        credential_id: str,
        request: UpdateProviderCredentialRequest,
        *,
        user_id: str,
    ) -> OrganizationCredentialSummary:
        """Rotate one provider credential without changing its stable ID."""
        await _require_admin_membership(
            session,
            organization_id=organization_id,
            user_id=user_id,
        )
        record = await self._get_provider_credential(
            session,
            organization_id=organization_id,
            credential_id=credential_id,
        )
        if (
            request.auth_scheme is not None
            and record.auth_scheme != request.auth_scheme
        ):
            raise ValueError("Provider credential authentication type cannot change.")
        auth_scheme = request.auth_scheme
        if auth_scheme is None:
            if record.auth_scheme not in _PROVIDER_AUTH_SCHEMES:
                raise ValueError(
                    "Stored provider credential authentication is invalid."
                )
            auth_scheme = record.auth_scheme
        value = request.value
        if value is None:
            value = await self._cipher.decrypt(
                record.ciphertext,
                key_name=record.kms_key_name,
            )
            if request.region is not None:
                if auth_scheme not in AWS_AUTH_SCHEMES:
                    raise ValueError("Only AWS credentials have a region.")
                value = _with_metadata_field(value, "region", request.region)
            if request.endpoint is not None:
                if auth_scheme != AZURE_API_KEY_SCHEME:
                    raise ValueError(
                        "Only Microsoft Azure credentials have an endpoint."
                    )
                value = _with_metadata_field(value, "endpoint", request.endpoint)
        label, provider, safe_metadata = _normalize_provider_credential_request(
            label=request.label,
            provider=record.provider or "",
            auth_scheme=auth_scheme,
            value=value,
        )
        if request.value is not None:
            await self._require_accepted_key(
                provider=provider, auth_scheme=auth_scheme, value=request.value
            )
        now = datetime.now(tz=UTC)
        record.label = label
        record.safe_metadata = safe_metadata
        record.payload_version = 1
        record.ciphertext = await self._cipher.encrypt(value)
        record.kms_key_name = self._cipher.key_name
        record.value_fingerprint = _value_fingerprint(value)
        record.updated_by_user_id = user_id
        record.updated_at = now
        await session.commit()
        return self._build_summary(record)

    async def delete_provider_credential(
        self,
        session: AsyncSession,
        organization_id: str,
        credential_id: str,
        *,
        user_id: str,
    ) -> OrganizationCredentialSummary:
        """Soft-delete one unreferenced organization secret by stable ID."""
        await _require_admin_membership(
            session,
            organization_id=organization_id,
            user_id=user_id,
        )
        # Provider-less secrets from before provider credentials can no longer
        # be created or rotated, so this is the only way to remove them.
        record = await self._get_organization_secret(
            session,
            organization_id=organization_id,
            credential_id=credential_id,
        )
        await self._ensure_credential_not_referenced(
            session,
            organization_id=organization_id,
            record=record,
        )
        if record.deleted_at is None:
            now = datetime.now(tz=UTC)
            record.deleted_at = now
            record.updated_at = now
            record.updated_by_user_id = user_id
            await session.commit()
        return self._build_summary(record)

    async def upsert_oauth_credential(
        self,
        session: AsyncSession,
        organization_id: str,
        *,
        name: str,
        credential: SubscriptionOAuthCredential,
        encrypted_value: str,
        user_id: str,
        reconnect_name: str | None = None,
    ) -> UpsertOrganizationCredentialResult:
        """Reconnect one user subscription, or connect another one.

        `reconnect_name` replaces that subscription. Otherwise a live
        subscription for the same account email is replaced, and anything else
        is a new connection under the first free `name`, `name_2`, ... name.
        The label is the user's own name for the subscription; the account
        email is display metadata.
        """
        await _require_membership(
            session,
            organization_id=organization_id,
            user_id=user_id,
        )
        now = datetime.now(tz=UTC)
        records = list(
            await session.scalars(
                select(OrganizationCredential).where(
                    OrganizationCredential.scope == "user",
                    OrganizationCredential.owner_user_id == user_id,
                )
            )
        )
        by_name = {record.name: record for record in records}
        live = [
            record
            for record in records
            if record.deleted_at is None
            and record.credential_kind == "oauth"
            and record.oauth_provider == credential.provider.value
        ]
        record: OrganizationCredential | None
        if reconnect_name is not None:
            record = by_name.get(normalize_environment_variable_name(reconnect_name))
            if record is None or record not in live:
                raise OrganizationCredentialNotFoundError(
                    f"Unknown subscription credential {reconnect_name!r}."
                )
        else:
            record = next(
                (
                    candidate
                    for candidate in live
                    if _same_subscription_account(candidate, credential)
                ),
                None,
            )
        created = record is None
        if record is None:
            new_name = _free_subscription_name(
                normalize_environment_variable_name(name), by_name
            )
            record = by_name.get(new_name)
            if record is None:
                record = OrganizationCredential(
                    id=generate_prefixed_id("cred"),
                    organization_id=None,
                    owner_user_id=user_id,
                    scope="user",
                    name=new_name,
                    created_by_user_id=user_id,
                    last_used_at=None,
                )
                session.add(record)
            # A revived name is a new connection: it joins the end of the order.
            record.created_at = now
            record.last_used_at = None
            record.unavailable_until = None
            record.unavailable_reason = None
            record.model_holds = {}
            record.subscription_activated_at = None
            record.auto_redeem_resets = False
            record.label = None
        elif not _same_subscription_account(record, credential):
            # Reconnecting a card to another (or an unidentified) account must not
            # inherit the previous account's holds or banked-reset choice.
            record.unavailable_until = None
            record.unavailable_reason = None
            record.model_holds = {}
            record.auto_redeem_resets = False
        record.credential_kind = "oauth"
        record.oauth_provider = credential.provider.value
        record.ciphertext = encrypted_value
        record.kms_key_name = self._cipher.key_name
        record.value_fingerprint = _value_fingerprint(credential.access_token)
        metadata = credential.safe_metadata()
        if credential.workspace_id is None and not created:
            # A sign-in whose workspace could not be read keeps the one the
            # connection already knew; a new connection reusing a disconnected
            # one's name knows none.
            known = record.safe_metadata or {}
            for key in ("workspace_id", "workspace_name"):
                if key in known:
                    metadata[key] = known[key]
        record.safe_metadata = metadata
        record.updated_by_user_id = user_id
        record.updated_at = now
        record.deleted_at = None

        await session.commit()
        return UpsertOrganizationCredentialResult(
            credential=await self._user_subscription_summary(session, record),
            created=created,
        )

    async def delete_user_credential(
        self,
        session: AsyncSession,
        organization_id: str,
        name: str,
        *,
        user_id: str,
    ) -> OrganizationCredentialSummary:
        """Soft-delete the caller's own subscription credential."""
        await _require_membership(
            session,
            organization_id=organization_id,
            user_id=user_id,
        )
        record = await self._get_user_credential(
            session,
            owner_user_id=user_id,
            name=name,
        )
        if record.deleted_at is None:
            now = datetime.now(tz=UTC)
            record.deleted_at = now
            record.updated_at = now
            record.updated_by_user_id = user_id
            await session.commit()
        return self._build_summary(record)

    async def mark_user_oauth_unavailable(
        self,
        session: AsyncSession,
        *,
        user_id: str,
        provider: SubscriptionOAuthProvider,
        until: datetime,
        reason: str,
        credential_id: str | None = None,
        model: str | None = None,
    ) -> UserSubscriptionHold:
        """Hold one exhausted subscription until its reset; activate the next.

        Without `credential_id`, the subscription routing currently uses is held.
        With `model`, only that model is held: the subscription stays active
        for its other models, and `next_available` says the hold landed.
        """
        records = await live_user_subscriptions(
            session, user_id=user_id, provider=provider
        )
        if credential_id is None:
            held_records = [
                candidate
                for candidate in records
                if _active_unavailable_until(candidate) is not None
            ]
            # Older routing backends cannot name the exhausted credential. A
            # repeated report extends the newest hold instead of exhausting
            # the active failover target.
            record = (
                max(
                    held_records,
                    key=lambda candidate: _active_unavailable_until(candidate),
                )
                if held_records
                else active_user_subscription(records)
            )
        else:
            record = next((r for r in records if r.id == credential_id), None)
        if record is None:
            return UserSubscriptionHold(
                updated=False, next_available=False, credential_id=None
            )
        if model is not None:
            _hold_model(record, model=model, until=until, reason=reason)
            await session.commit()
            return UserSubscriptionHold(
                updated=True, next_available=True, credential_id=record.id
            )
        # A hold only ever grows: a later or concurrent report with an earlier
        # reset must not undo a longer one (such as a Codex weekly window).
        current = _active_unavailable_until(record)
        if current is None or normalize_utc(until) > current:
            record.unavailable_until = until
            record.unavailable_reason = reason
        next_active = activate_user_subscription(records)
        await session.commit()
        return UserSubscriptionHold(
            updated=True,
            next_available=next_active is not None,
            credential_id=record.id,
        )

    async def record_user_oauth_usage(
        self,
        session: AsyncSession,
        *,
        user_id: str,
        credential_id: str,
        utilization: float,
        resets_at: datetime,
        windows: tuple[SubscriptionUsageWindow, ...],
        account: dict[str, str] | None = None,
    ) -> bool:
        """Store how much of its quota a subscription last reported used, and
        the plan and workspace read with it."""
        # Locked like a token refresh, so neither write drops the other's keys.
        record = await session.scalar(
            select(OrganizationCredential)
            .where(
                OrganizationCredential.id == credential_id,
                OrganizationCredential.scope == "user",
                OrganizationCredential.owner_user_id == user_id,
                OrganizationCredential.credential_kind == "oauth",
                OrganizationCredential.deleted_at.is_(None),
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if record is None:
            return False
        usage = SubscriptionUsage(
            utilization=utilization,
            resets_at=normalize_utc(resets_at),
            windows=tuple(
                SubscriptionUsageWindow(
                    model_family=window.model_family,
                    minutes=window.minutes,
                    utilization=window.utilization,
                    resets_at=normalize_utc(window.resets_at),
                )
                for window in windows
            ),
        )
        now = datetime.now(tz=UTC)
        if windows:
            previous = current_subscription_usage(record)
            reported = {(window.model_family, window.minutes) for window in windows}
            retained = tuple(
                window
                for window in (previous.windows if previous else ())
                if (window.model_family, window.minutes) not in reported
            )
            usage = (
                SubscriptionUsage.from_windows((*retained, *usage.windows), now=now)
                or usage
            )
        record.safe_metadata = {
            **record.safe_metadata,
            **(account or {}),
            **usage.metadata(observed_at=now),
        }
        await session.commit()
        return True

    async def set_auto_redeem_resets(
        self,
        session: AsyncSession,
        organization_id: str,
        name: str,
        *,
        user_id: str,
        enabled: bool,
    ) -> OrganizationCredentialSummary:
        """Let Dari spend one subscription's banked Codex or Claude Code resets."""
        record = await self.resettable_subscription(
            session, organization_id, name, user_id=user_id
        )
        if record.auto_redeem_resets != enabled:
            record.auto_redeem_resets = enabled
            record.updated_at = datetime.now(tz=UTC)
            record.updated_by_user_id = user_id
            await session.commit()
        return await self._user_subscription_summary(session, record)

    async def resettable_subscription(
        self,
        session: AsyncSession,
        organization_id: str,
        name: str,
        *,
        user_id: str,
    ) -> OrganizationCredential:
        """The caller's own ChatGPT or Claude Code subscription, which banks resets."""
        await _require_membership(
            session,
            organization_id=organization_id,
            user_id=user_id,
        )
        record = await self._get_user_credential(
            session,
            owner_user_id=user_id,
            name=name,
        )
        if record.deleted_at is not None:
            raise OrganizationCredentialNotFoundError(
                f"Unknown organization credential {record.name!r}."
            )
        if record.oauth_provider not in {
            SubscriptionOAuthProvider.OPENAI_CODEX.value,
            SubscriptionOAuthProvider.ANTHROPIC_CLAUDE_CODE.value,
        }:
            raise ValueError(
                "Only ChatGPT and Claude Code subscriptions have banked resets."
            )
        return record

    async def rename_user_subscription(
        self,
        session: AsyncSession,
        organization_id: str,
        name: str,
        *,
        user_id: str,
        label: str | None,
    ) -> OrganizationCredentialSummary:
        """Name one of the caller's subscriptions; an empty name clears it."""
        await _require_membership(
            session,
            organization_id=organization_id,
            user_id=user_id,
        )
        record = await self._get_user_credential(
            session,
            owner_user_id=user_id,
            name=name,
        )
        if record.deleted_at is not None or record.credential_kind != "oauth":
            raise OrganizationCredentialNotFoundError(
                f"Unknown subscription credential {record.name!r}."
            )
        normalized = (label or "").strip() or None
        if normalized is not None and len(normalized) > 120:
            raise ValueError("Subscription name must be at most 120 characters.")
        if record.label != normalized:
            record.label = normalized
            record.updated_at = datetime.now(tz=UTC)
            record.updated_by_user_id = user_id
            await session.commit()
        return await self._user_subscription_summary(session, record)

    async def mark_credential_available(
        self,
        session: AsyncSession,
        organization_id: str,
        name: str,
        *,
        user_id: str,
    ) -> OrganizationCredentialSummary:
        """Clear a usage-limit hold on the caller's own subscription credential."""
        await _require_membership(
            session,
            organization_id=organization_id,
            user_id=user_id,
        )
        record = await self._get_user_credential(
            session,
            owner_user_id=user_id,
            name=name,
        )
        if record.deleted_at is not None:
            raise OrganizationCredentialNotFoundError(
                f"Unknown organization credential {record.name!r}."
            )
        if (
            record.unavailable_until is not None
            or record.unavailable_reason is not None
            or record.model_holds
        ):
            record.unavailable_until = None
            record.unavailable_reason = None
            record.model_holds = {}
            record.updated_at = datetime.now(tz=UTC)
            record.updated_by_user_id = user_id
            await session.commit()
        return await self._user_subscription_summary(session, record)

    async def _get_provider_credential(
        self,
        session: AsyncSession,
        *,
        organization_id: str,
        credential_id: str,
    ) -> OrganizationCredential:
        record = await self._get_organization_secret(
            session,
            organization_id=organization_id,
            credential_id=credential_id,
        )
        if record.provider is None or record.auth_scheme not in _PROVIDER_AUTH_SCHEMES:
            raise OrganizationCredentialNotFoundError(
                f"Unknown provider credential {credential_id!r}."
            )
        return record

    async def _get_organization_secret(
        self,
        session: AsyncSession,
        *,
        organization_id: str,
        credential_id: str,
    ) -> OrganizationCredential:
        record = await session.scalar(
            select(OrganizationCredential).where(
                OrganizationCredential.id == credential_id,
                OrganizationCredential.scope == "organization",
                OrganizationCredential.organization_id == organization_id,
                OrganizationCredential.deleted_at.is_(None),
            )
        )
        if record is None or record.credential_kind != "secret":
            raise OrganizationCredentialNotFoundError(
                f"Unknown provider credential {credential_id!r}."
            )
        return record

    async def _ensure_credential_not_referenced(
        self,
        session: AsyncSession,
        *,
        organization_id: str,
        record: OrganizationCredential,
    ) -> None:
        router_binding = await session.scalar(
            select(ModelRouterProviderCredentialBinding)
            .join(
                ModelRouter,
                ModelRouter.id == ModelRouterProviderCredentialBinding.router_id,
            )
            .where(
                ModelRouterProviderCredentialBinding.credential_id == record.id,
                ModelRouter.deleted_at.is_(None),
            )
        )
        if router_binding is not None:
            raise ValueError(
                f"Credential {record.name!r} is used by model router {router_binding.router_id!r}."
            )
        referenced = await session.scalar(
            select(RoutingModelCatalogRecord).where(
                RoutingModelCatalogRecord.organization_id == organization_id,
                RoutingModelCatalogRecord.credential_id == record.id,
            )
        )
        if referenced is not None:
            raise ValueError(
                f"Credential {record.name!r} is used by custom router provider {referenced.provider!r}."
            )

    async def _get_user_credential(
        self,
        session: AsyncSession,
        *,
        owner_user_id: str,
        name: str,
    ) -> OrganizationCredential:
        normalized_name = normalize_environment_variable_name(name)
        record = await session.scalar(
            select(OrganizationCredential).where(
                OrganizationCredential.scope == "user",
                OrganizationCredential.owner_user_id == owner_user_id,
                OrganizationCredential.name == normalized_name,
            )
        )
        if record is None:
            raise OrganizationCredentialNotFoundError(
                f"Unknown organization credential {normalized_name!r}."
            )
        return record

    async def _user_subscription_summary(
        self,
        session: AsyncSession,
        record: OrganizationCredential,
    ) -> OrganizationCredentialSummary:
        if record.owner_user_id is None or record.oauth_provider is None:
            return self._build_summary(record)
        active = active_user_subscription(
            await live_user_subscriptions(
                session,
                user_id=record.owner_user_id,
                provider=SubscriptionOAuthProvider(record.oauth_provider),
            )
        )
        return self._build_summary(
            record, active=active is not None and active.id == record.id
        )

    @staticmethod
    def _build_summary(
        record: OrganizationCredential,
        *,
        active: bool = False,
    ) -> OrganizationCredentialSummary:
        return OrganizationCredentialSummary(
            id=record.id,
            name=record.name,
            label=record.label,
            provider=record.provider,
            auth_scheme=record.auth_scheme,
            safe_metadata={
                str(key): str(value) for key, value in record.safe_metadata.items()
            },
            payload_version=record.payload_version,
            credential_kind=(
                "oauth" if record.credential_kind == "oauth" else "secret"
            ),
            credential_scope=("user" if record.scope == "user" else "organization"),
            owner_user_id=record.owner_user_id,
            oauth_provider=(
                SubscriptionOAuthProvider(record.oauth_provider)
                if record.oauth_provider is not None
                else None
            ),
            created_by_user_id=record.created_by_user_id,
            updated_by_user_id=record.updated_by_user_id,
            created_at=normalize_utc(record.created_at),
            updated_at=normalize_utc(record.updated_at),
            last_used_at=normalize_utc(record.last_used_at),
            unavailable_until=_active_unavailable_until(record),
            unavailable_reason=(
                record.unavailable_reason
                if _active_unavailable_until(record) is not None
                else None
            ),
            model_holds=active_model_holds(record),
            subscription_active=active,
            auto_redeem_resets=record.auto_redeem_resets,
            deleted_at=normalize_utc(record.deleted_at),
            usage=shown_subscription_usage(record),
        )


def current_subscription_usage(
    record: OrganizationCredential,
) -> SubscriptionUsage | None:
    """The last reported usage of every window that has not reset.

    A short window resetting leaves the longer ones in force, so the binding
    window is the most used of those still running.
    """
    try:
        utilization = float(record.safe_metadata["usage_utilization"])
        resets_at = datetime.fromisoformat(record.safe_metadata["usage_resets_at"])
    except (KeyError, ValueError):
        return None
    now = datetime.now(tz=UTC)
    reported = json.loads(record.safe_metadata.get("usage_windows", "[]"))
    # Usage reported without per-window detail has only the binding window.
    if not reported:
        if normalize_utc(resets_at) <= now:
            return None
        return SubscriptionUsage(utilization=utilization, resets_at=resets_at)
    return SubscriptionUsage.from_windows(
        (
            SubscriptionUsageWindow(
                model_family=item.get("model_family"),
                minutes=int(item["minutes"]),
                utilization=float(item["utilization"]),
                resets_at=normalize_utc(datetime.fromisoformat(item["resets_at"])),
            )
            for item in reported
        ),
        now=now,
    )


def shown_subscription_usage(
    record: OrganizationCredential,
) -> SubscriptionUsage | None:
    """The usage to show: every running window, a held plan's window full.

    A hold ends when the window that ran out resets, so the shared window
    resetting with it shows full. Usage reported without per-window detail,
    and holds without a matching window, are named by how far off their reset
    is: only a weekly or monthly window resets more than five hours out, and
    only OpenCode Go's monthly one more than a week.
    """
    now = datetime.now(tz=UTC)

    def inferred(resets_at: datetime) -> int:
        left = resets_at - now
        if left > timedelta(minutes=WEEK_MINUTES):
            return MONTH_MINUTES
        if left > timedelta(minutes=FIVE_HOUR_MINUTES):
            return WEEK_MINUTES
        return FIVE_HOUR_MINUTES

    usage = current_subscription_usage(record)
    windows = list(usage.windows) if usage is not None else []
    if usage is not None and not windows:
        resets_at = normalize_utc(usage.resets_at)
        windows = [
            SubscriptionUsageWindow(
                minutes=inferred(resets_at),
                utilization=usage.utilization,
                resets_at=resets_at,
            )
        ]
    held = _active_unavailable_until(record)
    if held is not None:
        # The hold is the plan's; it never fills a model family's window.
        closest = min(
            (window for window in windows if window.model_family is None),
            key=lambda window: abs(window.resets_at - held),
            default=None,
        )
        minutes = (
            closest.minutes
            if closest is not None
            and abs(closest.resets_at - held) < timedelta(minutes=15)
            else inferred(held)
        )
        windows = sorted(
            [
                *(
                    window
                    for window in windows
                    if window.model_family is not None or window.minutes != minutes
                ),
                SubscriptionUsageWindow(
                    minutes=minutes, utilization=1, resets_at=held
                ),
            ],
            key=lambda window: (window.minutes, window.model_family or ""),
        )
    if not windows:
        return None
    return SubscriptionUsage(
        utilization=usage.utilization if usage is not None else 1,
        resets_at=usage.resets_at if usage is not None else windows[-1].resets_at,
        windows=tuple(windows),
    )


def _account_email(record: OrganizationCredential) -> str | None:
    return record.safe_metadata.get("account_email")


def _same_subscription_account(
    record: OrganizationCredential, credential: SubscriptionOAuthCredential
) -> bool:
    """Whether a sign-in is the account a stored connection holds. One email
    can belong to several ChatGPT workspaces or Claude organizations, each its
    own subscription, so the workspace decides when both know it; a connection
    saved before workspaces were recorded falls back to its email, and to
    whether it is a personal plan when both sides say, so a Team sign-in never
    takes over a personal one."""
    workspace = record.safe_metadata.get("workspace_id")
    if workspace is not None:
        # A sign-in whose workspace could not be read never takes over a
        # connection that knows its own: it may be another workspace.
        return workspace == credential.workspace_id
    if (
        credential.account_email is None
        or _account_email(record) != credential.account_email
    ):
        return False
    personal = _personal_connection(record)
    return (
        personal is None
        or credential.workspace_name is None
        or personal == (credential.workspace_name == "Personal")
    )


def _personal_connection(record: OrganizationCredential) -> bool | None:
    """Whether a stored connection is a personal plan, None when unknown."""
    if name := record.safe_metadata.get("workspace_name"):
        return name == "Personal"
    plan = record.safe_metadata.get("plan")
    return None if plan is None else plan in _PERSONAL_PLANS


# Plan labels older connections stored for a personal account.
_PERSONAL_PLANS = {"Free", "Go", "Plus", "Pro", "Max", "Ultra"}


def _active_unavailable_until(record: OrganizationCredential) -> datetime | None:
    until = normalize_utc(record.unavailable_until)
    return until if until is not None and until > datetime.now(tz=UTC) else None


def active_model_holds(
    record: OrganizationCredential,
) -> tuple[SubscriptionModelHold, ...]:
    """The subscription's per-model holds that have not reset, by model."""
    now = datetime.now(tz=UTC)
    holds = (
        SubscriptionModelHold(
            model=model,
            display_name=_model_display_name(model),
            unavailable_until=datetime.fromisoformat(hold["until"]),
            reason=hold["reason"],
        )
        for model, hold in (record.model_holds or {}).items()
    )
    return tuple(
        sorted(
            (hold for hold in holds if hold.unavailable_until > now),
            key=lambda hold: hold.model,
        )
    )


def _model_display_name(model: str) -> str:
    """The catalog's name for a model; a model it does not list keeps its id."""
    return next(
        (
            entry.display_name
            for entry in catalog_document().models
            if entry.id == model
        ),
        model,
    )


def _hold_model(
    record: OrganizationCredential,
    *,
    model: str,
    until: datetime,
    reason: str,
) -> None:
    """Hold one model; a hold only grows, and reset holds are dropped."""
    holds = {hold.model: hold for hold in active_model_holds(record)}
    current = holds.get(model)
    if until.tzinfo is None:
        until = until.replace(tzinfo=UTC)
    if current is None or until > current.unavailable_until:
        holds[model] = SubscriptionModelHold(
            model=model,
            display_name=_model_display_name(model),
            unavailable_until=until,
            reason=reason,
        )
    # Reassigned, not mutated, so the JSON column change is persisted.
    record.model_holds = {
        hold.model: {
            "until": hold.unavailable_until.isoformat(),
            "reason": hold.reason,
        }
        for hold in holds.values()
    }


@dataclass(frozen=True, slots=True)
class UserSubscriptionHold:
    """Whether a hold landed, and whether another subscription now serves."""

    updated: bool
    next_available: bool
    # The subscription the hold landed on.
    credential_id: str | None


async def live_user_subscriptions(
    session: AsyncSession,
    *,
    user_id: str,
    provider: SubscriptionOAuthProvider,
) -> list[OrganizationCredential]:
    """One user's connected subscriptions for a provider, in connection order."""
    return list(
        await session.scalars(
            select(OrganizationCredential)
            .where(
                OrganizationCredential.scope == "user",
                OrganizationCredential.owner_user_id == user_id,
                OrganizationCredential.credential_kind == "oauth",
                OrganizationCredential.oauth_provider == provider.value,
                OrganizationCredential.deleted_at.is_(None),
            )
            .order_by(
                OrganizationCredential.created_at.asc(),
                OrganizationCredential.id.asc(),
            )
        )
    )


def active_user_subscription(
    records: list[OrganizationCredential], *, model: str | None = None
) -> OrganizationCredential | None:
    """The subscription routing uses now, or None when every one is held.

    The most recently activated subscription stays in use until it is held;
    then the next one in connection order (wrapping) takes over.
    """
    ordered = sorted(records, key=lambda r: (normalize_utc(r.created_at), r.id))
    current = _current_user_subscription(ordered)
    if current is None:
        return None
    start = ordered.index(current)
    for offset in range(len(ordered)):
        candidate = ordered[(start + offset) % len(ordered)]
        if _active_unavailable_until(candidate) is None and (
            model is None
            or all(hold.model != model for hold in active_model_holds(candidate))
        ):
            return candidate
    return None


def activate_user_subscription(
    records: list[OrganizationCredential],
) -> OrganizationCredential | None:
    """Persist the subscription routing uses now as the active one."""
    selected = active_user_subscription(records)
    if selected is not None and (
        selected.subscription_activated_at is None
        or selected is not _current_user_subscription(records)
    ):
        selected.subscription_activated_at = datetime.now(tz=UTC)
    return selected


def _free_subscription_name(
    base_name: str,
    by_name: dict[str, OrganizationCredential],
) -> str:
    index = 1
    name = base_name
    while name in by_name and by_name[name].deleted_at is None:
        index += 1
        name = f"{base_name}_{index}"
    return name


def _current_user_subscription(
    records: list[OrganizationCredential],
) -> OrganizationCredential | None:
    ordered = sorted(records, key=lambda r: (normalize_utc(r.created_at), r.id))
    activated = [r for r in ordered if r.subscription_activated_at is not None]
    if not activated:
        return ordered[0] if ordered else None
    return max(activated, key=lambda r: normalize_utc(r.subscription_activated_at))


def normalize_environment_variable_name(value: str) -> str:
    """Normalize and validate one env-var-safe identifier."""
    return _normalize_environment_variable_name(
        value,
        non_string_error="Credential name must match ^[A-Z_][A-Z0-9_]*$.",
        empty_error="Credential name must be non-empty.",
        invalid_error="Credential name must match ^[A-Z_][A-Z0-9_]*$.",
    )


def _with_metadata_field(value: str, field: str, replacement: str) -> str:
    try:
        material = json.loads(value)
    except json.JSONDecodeError as exc:
        raise ValueError("Stored provider credential is invalid.") from exc
    if not isinstance(material, dict):
        raise ValueError("Stored provider credential is invalid.")
    material[field] = replacement
    return json.dumps(material, sort_keys=True, separators=(",", ":"))


def _normalize_provider_credential_request(
    *,
    label: str,
    provider: str,
    auth_scheme: CredentialAuthScheme,
    value: str,
) -> tuple[str, str, dict[str, str]]:
    normalized_label = label.strip()
    if not normalized_label:
        raise ValueError("Credential label must be non-empty.")
    if len(normalized_label) > 120:
        raise ValueError("Credential label must be at most 120 characters.")
    normalized_provider = normalize_provider_name(provider)
    if auth_scheme not in _PROVIDER_AUTH_SCHEMES:
        raise ValueError(
            "Provider credentials must use API key, AWS SigV4, AWS AssumeRole, "
            "or Microsoft Azure authentication."
        )
    if auth_scheme in AWS_AUTH_SCHEMES and normalized_provider != "amazon-bedrock":
        raise ValueError("AWS credentials are only supported for Amazon Bedrock.")
    if (auth_scheme == AZURE_API_KEY_SCHEME) != endpoint_from_credential(
        normalized_provider
    ):
        raise ValueError(
            "Microsoft Azure credentials carry the resource endpoint and are only "
            "supported for the Microsoft Azure provider."
        )
    if not value.strip():
        raise ValueError("Credential value must be non-empty.")
    if auth_scheme == "api_key":
        return normalized_label, normalized_provider, {}

    try:
        material = json.loads(value)
    except json.JSONDecodeError as exc:
        raise ValueError("Provider credential payload is invalid.") from exc
    if auth_scheme == AZURE_API_KEY_SCHEME:
        azure = normalize_azure_api_key_auth(material)
        return normalized_label, normalized_provider, {"endpoint": azure.endpoint}
    if auth_scheme == "aws_assume_role":
        auth = normalize_aws_assume_role_auth(material)
        return (
            normalized_label,
            normalized_provider,
            {
                "region": auth.region,
                "role_arn": auth.role_arn,
                "external_id": auth.external_id,
            },
        )
    if not isinstance(material, dict) or material.get("type") != "aws_sigv4":
        raise ValueError("AWS SigV4 credential payload is invalid.")
    region = material.get("region")
    if (
        not isinstance(region, str)
        or re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)+-[0-9]+", region) is None
    ):
        raise ValueError("AWS SigV4 credential region is invalid.")
    for field in ("access_key_id", "secret_access_key"):
        if not isinstance(material.get(field), str) or not material[field].strip():
            raise ValueError("AWS SigV4 credential payload is invalid.")
    session_token = material.get("session_token")
    if session_token is not None and (
        not isinstance(session_token, str) or not session_token.strip()
    ):
        raise ValueError("AWS SigV4 credential payload is invalid.")
    return normalized_label, normalized_provider, {"region": region}


def _provider_credential_name(provider: str, credential_id: str) -> str:
    normalized_provider = re.sub(r"[^A-Z0-9]+", "_", provider.upper()).strip("_")
    suffix = re.sub(r"[^A-Z0-9]+", "", credential_id.upper())[-12:]
    return f"PROVIDER_{normalized_provider}_{suffix}"
