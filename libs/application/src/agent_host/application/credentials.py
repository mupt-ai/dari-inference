"""Application services for organization credential management."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
import hashlib
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.contracts import (
    OrganizationCredentialSummary,
    UpsertOrganizationCredentialRequest,
    UpsertOrganizationCredentialResult,
)
from agent_host.contracts.environment_variables import (
    normalize_environment_variable_name as _normalize_environment_variable_name,
)
from agent_host.db import (
    Organization,
    OrganizationCredential,
    OrganizationMembership,
)
from agent_host.domain import OrganizationRole, generate_prefixed_id

from .errors import (
    OrganizationAccessError,
    OrganizationCredentialNotFoundError,
    OrganizationNotFoundError,
    OrganizationPermissionError,
)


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
        """List non-deleted credentials for one accessible organization."""
        await self._require_admin_membership(
            session,
            organization_id=organization_id,
            user_id=user_id,
        )
        result = await session.execute(
            select(OrganizationCredential)
            .where(
                OrganizationCredential.organization_id == organization_id,
                OrganizationCredential.deleted_at.is_(None),
            )
            .order_by(
                OrganizationCredential.name.asc(),
                OrganizationCredential.id.asc(),
            )
        )
        return [self._build_summary(record) for record in result.scalars()]

    async def upsert_credential(
        self,
        session: AsyncSession,
        organization_id: str,
        request: UpsertOrganizationCredentialRequest,
        *,
        user_id: str,
    ) -> UpsertOrganizationCredentialResult:
        """Create or update one encrypted organization credential."""
        await self._require_admin_membership(
            session,
            organization_id=organization_id,
            user_id=user_id,
        )
        name = normalize_environment_variable_name(request.name)
        if request.value == "":
            raise ValueError("Credential value must be non-empty.")

        now = datetime.now(tz=UTC)
        ciphertext = await self._cipher.encrypt(request.value)
        result = await session.execute(
            select(OrganizationCredential).where(
                OrganizationCredential.organization_id == organization_id,
                OrganizationCredential.name == name,
            )
        )
        record = result.scalar_one_or_none()
        created = record is None
        if record is None:
            record = OrganizationCredential(
                id=generate_prefixed_id("cred"),
                organization_id=organization_id,
                name=name,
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

    async def delete_credential(
        self,
        session: AsyncSession,
        organization_id: str,
        name: str,
        *,
        user_id: str,
    ) -> OrganizationCredentialSummary:
        """Soft-delete one organization credential."""
        await self._require_admin_membership(
            session,
            organization_id=organization_id,
            user_id=user_id,
        )
        record = await self._get_credential(
            session,
            organization_id=organization_id,
            name=name,
        )
        if record.deleted_at is None:
            now = datetime.now(tz=UTC)
            record.deleted_at = now
            record.updated_at = now
            record.updated_by_user_id = user_id
            await session.commit()
        return self._build_summary(record)

    @staticmethod
    async def _require_admin_membership(
        session: AsyncSession,
        *,
        organization_id: str,
        user_id: str,
    ) -> OrganizationMembership:
        organization = await session.get(Organization, organization_id)
        if organization is None:
            raise OrganizationNotFoundError(
                f"Unknown organization {organization_id!r}."
            )

        membership = await session.get(
            OrganizationMembership,
            {"organization_id": organization_id, "user_id": user_id},
        )
        if membership is None:
            raise OrganizationAccessError(
                f"User {user_id!r} cannot access organization {organization_id!r}."
            )
        if membership.role not in {OrganizationRole.OWNER, OrganizationRole.ADMIN}:
            raise OrganizationPermissionError(
                f"User {user_id!r} cannot manage organization {organization_id!r}."
            )
        return membership

    async def _get_credential(
        self,
        session: AsyncSession,
        *,
        organization_id: str,
        name: str,
    ) -> OrganizationCredential:
        normalized_name = normalize_environment_variable_name(name)
        result = await session.execute(
            select(OrganizationCredential).where(
                OrganizationCredential.organization_id == organization_id,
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
            created_by_user_id=record.created_by_user_id,
            updated_by_user_id=record.updated_by_user_id,
            created_at=_normalize_utc(record.created_at),
            updated_at=_normalize_utc(record.updated_at),
            last_used_at=_normalize_utc(record.last_used_at),
            deleted_at=_normalize_utc(record.deleted_at),
        )


def normalize_environment_variable_name(value: str) -> str:
    """Normalize and validate one env-var-safe identifier."""
    return _normalize_environment_variable_name(
        value,
        non_string_error="Credential name must match ^[A-Z_][A-Z0-9_]*$.",
        empty_error="Credential name must be non-empty.",
        invalid_error="Credential name must match ^[A-Z_][A-Z0-9_]*$.",
    )


def _normalize_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value


def _value_fingerprint(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()
