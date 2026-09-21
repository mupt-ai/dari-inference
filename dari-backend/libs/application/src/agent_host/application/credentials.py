"""Application services for organization credential management."""

from __future__ import annotations

from datetime import UTC, datetime
import hashlib
import json
import re
from typing import Protocol

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.contracts import (
    CredentialAuthScheme,
    CredentialScope,
    CreateOrganizationCredentialRequest,
    CreateProviderCredentialRequest,
    OrganizationCredentialSummary,
    SubscriptionOAuthCredential,
    SubscriptionOAuthProvider,
    UpsertOrganizationCredentialRequest,
    UpsertOrganizationCredentialResult,
    UpdateProviderCredentialRequest,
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
from .routing_model_catalog import normalize_provider_name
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


class OrganizationCredentialService:
    """Store and manage encrypted organization credentials."""

    def __init__(self, *, cipher: CredentialCipher) -> None:
        self._cipher = cipher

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
        return [self._build_summary(record) for record in result.scalars()]

    async def create_credential(
        self,
        session: AsyncSession,
        organization_id: str,
        request: CreateOrganizationCredentialRequest,
        *,
        user_id: str,
    ) -> OrganizationCredentialSummary:
        """Create one encrypted organization credential."""
        await _require_admin_membership(
            session,
            organization_id=organization_id,
            user_id=user_id,
        )
        name = normalize_environment_variable_name(request.name)
        if request.value == "":
            raise ValueError("Credential value must be non-empty.")
        existing = await session.scalar(
            select(OrganizationCredential).where(
                OrganizationCredential.scope == "organization",
                OrganizationCredential.organization_id == organization_id,
                OrganizationCredential.name == name,
            )
        )
        if existing is not None and existing.deleted_at is None:
            raise ValueError(f"Credential {name!r} already exists.")
        now = datetime.now(tz=UTC)
        ciphertext = await self._cipher.encrypt(request.value)
        if existing is None:
            record = OrganizationCredential(
                id=generate_prefixed_id("cred"),
                organization_id=organization_id,
                owner_user_id=None,
                scope="organization",
                name=name,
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
        else:
            record = existing
            record.credential_kind = "secret"
            record.oauth_provider = None
            record.ciphertext = ciphertext
            record.kms_key_name = self._cipher.key_name
            record.value_fingerprint = _value_fingerprint(request.value)
            record.updated_by_user_id = user_id
            record.updated_at = now
            record.deleted_at = None
        await session.commit()
        return self._build_summary(record)

    async def upsert_credential(
        self,
        session: AsyncSession,
        organization_id: str,
        request: UpsertOrganizationCredentialRequest,
        *,
        user_id: str,
    ) -> UpsertOrganizationCredentialResult:
        """Create or update one encrypted organization credential."""
        await _require_admin_membership(
            session,
            organization_id=organization_id,
            user_id=user_id,
        )
        name = normalize_environment_variable_name(request.name)
        if request.value == "":
            raise ValueError("Credential value must be non-empty.")

        result = await session.execute(
            select(OrganizationCredential).where(
                OrganizationCredential.scope == "organization",
                OrganizationCredential.organization_id == organization_id,
                OrganizationCredential.name == name,
            )
        )
        record = result.scalar_one_or_none()
        if (
            record is not None
            and record.deleted_at is None
            and record.credential_kind == "oauth"
        ):
            raise ValueError(
                f"Credential {name!r} is a connected subscription credential. "
                "Delete it before replacing it with a secret."
            )

        now = datetime.now(tz=UTC)
        ciphertext = await self._cipher.encrypt(request.value)
        created = record is None
        if record is None:
            record = OrganizationCredential(
                id=generate_prefixed_id("cred"),
                organization_id=organization_id,
                owner_user_id=None,
                scope="organization",
                name=name,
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
        else:
            record.credential_kind = "secret"
            record.oauth_provider = None
            record.ciphertext = ciphertext
            record.kms_key_name = self._cipher.key_name
            record.value_fingerprint = _value_fingerprint(request.value)
            record.updated_by_user_id = user_id
            record.updated_at = now
            record.deleted_at = None

        await session.commit()
        return UpsertOrganizationCredentialResult(
            credential=self._build_summary(record),
            created=created,
        )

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
        label, _provider, safe_metadata = _normalize_provider_credential_request(
            label=request.label,
            provider=record.provider or "",
            auth_scheme=auth_scheme,
            value=value,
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
        """Soft-delete one unreferenced provider credential by stable ID."""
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
    ) -> UpsertOrganizationCredentialResult:
        """Create or replace one encrypted user subscription credential."""
        await _require_membership(
            session,
            organization_id=organization_id,
            user_id=user_id,
        )
        normalized_name = normalize_environment_variable_name(name)
        now = datetime.now(tz=UTC)
        result = await session.execute(
            select(OrganizationCredential).where(
                OrganizationCredential.scope == "user",
                OrganizationCredential.owner_user_id == user_id,
                OrganizationCredential.name == normalized_name,
            )
        )
        record = result.scalar_one_or_none()
        created = record is None
        if record is None:
            record = OrganizationCredential(
                id=generate_prefixed_id("cred"),
                organization_id=None,
                owner_user_id=user_id,
                scope="user",
                name=normalized_name,
                credential_kind="oauth",
                oauth_provider=credential.provider.value,
                ciphertext=encrypted_value,
                kms_key_name=self._cipher.key_name,
                value_fingerprint=_value_fingerprint(credential.access_token),
                created_by_user_id=user_id,
                updated_by_user_id=user_id,
                created_at=now,
                updated_at=now,
                last_used_at=None,
                deleted_at=None,
            )
            session.add(record)
        else:
            record.credential_kind = "oauth"
            record.oauth_provider = credential.provider.value
            record.ciphertext = encrypted_value
            record.kms_key_name = self._cipher.key_name
            record.value_fingerprint = _value_fingerprint(credential.access_token)
            record.updated_by_user_id = user_id
            record.updated_at = now
            record.deleted_at = None

        await session.commit()
        return UpsertOrganizationCredentialResult(
            credential=self._build_summary(record),
            created=created,
        )

    async def delete_credential(
        self,
        session: AsyncSession,
        organization_id: str,
        name: str,
        *,
        credential_scope: CredentialScope = "organization",
        user_id: str,
    ) -> OrganizationCredentialSummary:
        """Soft-delete one credential visible in an organization context."""
        if credential_scope == "organization":
            await _require_admin_membership(
                session,
                organization_id=organization_id,
                user_id=user_id,
            )
        else:
            await _require_membership(
                session,
                organization_id=organization_id,
                user_id=user_id,
            )
        record = await self._get_credential(
            session,
            organization_id=organization_id,
            owner_user_id=user_id,
            credential_scope=credential_scope,
            name=name,
        )
        if credential_scope == "organization":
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

    async def mark_user_oauth_unavailable(
        self,
        session: AsyncSession,
        *,
        user_id: str,
        provider: SubscriptionOAuthProvider,
        until: datetime,
        reason: str,
    ) -> bool:
        """Hold a user's subscription out of routing until the provider's reset."""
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
            return False
        record.unavailable_until = until
        record.unavailable_reason = reason
        await session.commit()
        return True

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
        record = await self._get_credential(
            session,
            organization_id=organization_id,
            owner_user_id=user_id,
            credential_scope="user",
            name=name,
        )
        if record.deleted_at is not None:
            raise OrganizationCredentialNotFoundError(
                f"Unknown organization credential {record.name!r}."
            )
        if (
            record.unavailable_until is not None
            or record.unavailable_reason is not None
        ):
            record.unavailable_until = None
            record.unavailable_reason = None
            record.updated_at = datetime.now(tz=UTC)
            record.updated_by_user_id = user_id
            await session.commit()
        return self._build_summary(record)

    async def _get_provider_credential(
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
        if (
            record is None
            or record.credential_kind != "secret"
            or record.provider is None
            or record.auth_scheme not in _PROVIDER_AUTH_SCHEMES
        ):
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

    async def _get_credential(
        self,
        session: AsyncSession,
        *,
        organization_id: str,
        owner_user_id: str,
        credential_scope: CredentialScope,
        name: str,
    ) -> OrganizationCredential:
        normalized_name = normalize_environment_variable_name(name)
        owner_filter = (
            OrganizationCredential.organization_id == organization_id
            if credential_scope == "organization"
            else OrganizationCredential.owner_user_id == owner_user_id
        )
        result = await session.execute(
            select(OrganizationCredential).where(
                OrganizationCredential.scope == credential_scope,
                owner_filter,
                OrganizationCredential.name == normalized_name,
            )
        )
        record = result.scalar_one_or_none()
        if record is None:
            raise OrganizationCredentialNotFoundError(
                f"Unknown organization credential {normalized_name!r}."
            )
        return record

    @staticmethod
    def _build_summary(record: OrganizationCredential) -> OrganizationCredentialSummary:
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
            deleted_at=normalize_utc(record.deleted_at),
        )


def _active_unavailable_until(record: OrganizationCredential) -> datetime | None:
    until = normalize_utc(record.unavailable_until)
    return until if until is not None and until > datetime.now(tz=UTC) else None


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
