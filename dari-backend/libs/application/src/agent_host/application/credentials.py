"""Application services for organization credential management."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
import hashlib
from typing import Protocol

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.contracts import (
    CredentialKind,
    CredentialScope,
    CreateOrganizationCredentialRequest,
    OrganizationCredentialSummary,
    SubscriptionOAuthCredential,
    SubscriptionOAuthProvider,
    UpsertOrganizationCredentialRequest,
    UpsertOrganizationCredentialResult,
)
from agent_host.contracts.helpers.datetimes import normalize_utc
from agent_host.contracts.environment_variables import (
    normalize_environment_variable_name as _normalize_environment_variable_name,
)
from agent_host.db import OrganizationCredential
from agent_host.db import RoutingModelCatalogEntry as RoutingModelCatalogRecord
from agent_host.domain import OrganizationRole, generate_prefixed_id

from .errors import OrganizationCredentialNotFoundError
from .organizations import _require_admin_membership, _require_membership


def _value_fingerprint(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


class CredentialCipher(Protocol):
    """Encrypt and decrypt persisted credential values."""

    @property
    def key_name(self) -> str:
        """Return the canonical key name used for fresh writes."""

    async def encrypt(self, plaintext: str) -> str:
        """Encrypt a plaintext credential value for storage."""

    async def decrypt(self, ciphertext: str, *, key_name: str) -> str:
        """Decrypt a stored credential value."""


@dataclass(frozen=True, slots=True)
class StoredOrganizationCredential:
    """One resolved plaintext credential for runtime use."""

    name: str
    value: str
    managed: bool = False
    credential_kind: CredentialKind = "secret"
    credential_scope: CredentialScope = "organization"
    owner_user_id: str | None = None
    oauth_provider: SubscriptionOAuthProvider | None = None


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
        if record.deleted_at is None:
            now = datetime.now(tz=UTC)
            record.deleted_at = now
            record.updated_at = now
            record.updated_by_user_id = user_id
            await session.commit()
        return self._build_summary(record)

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
            deleted_at=normalize_utc(record.deleted_at),
        )


def normalize_environment_variable_name(value: str) -> str:
    """Normalize and validate one env-var-safe identifier."""
    return _normalize_environment_variable_name(
        value,
        non_string_error="Credential name must match ^[A-Z_][A-Z0-9_]*$.",
        empty_error="Credential name must be non-empty.",
        invalid_error="Credential name must match ^[A-Z_][A-Z0-9_]*$.",
    )
