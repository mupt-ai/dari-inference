"""Application services for organization execution backend management."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
import hashlib
import json
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.contracts import (
    CreateExecutionBackendRequest,
    ExecutionBackendSummary,
)
from agent_host.db import ExecutionBackend, Organization, OrganizationMembership
from agent_host.domain import (
    ExecutionBackendProvider,
    ExecutionBackendStatus,
    OrganizationRole,
    generate_prefixed_id,
)

from .credentials import CredentialCipher
from .errors import (
    ExecutionBackendNotFoundError,
    OrganizationAccessError,
    OrganizationNotFoundError,
    OrganizationPermissionError,
)


class ExecutionBackendControlPlane(Protocol):
    """Provider-specific validation and compatibility checks."""

    async def validate_create_request(
        self,
        request: CreateExecutionBackendRequest,
    ) -> None:
        """Validate a new execution backend before it is persisted."""

    def validate_publish_selection(
        self,
        *,
        provider: ExecutionBackendProvider,
    ) -> None:
        """Validate that a stored backend can be selected for publish."""


@dataclass(frozen=True, slots=True)
class StoredExecutionBackend:
    """Decrypted execution backend config for runtime use."""

    id: str
    provider: ExecutionBackendProvider
    status: ExecutionBackendStatus
    config_json: dict[str, object]


class ExecutionBackendService:
    """Store and manage encrypted organization execution backends."""

    def __init__(
        self,
        *,
        cipher: CredentialCipher,
        control_plane: ExecutionBackendControlPlane,
    ) -> None:
        self._cipher = cipher
        self._control_plane = control_plane

    async def list_execution_backends(
        self,
        session: AsyncSession,
        organization_id: str,
        *,
        user_id: str,
    ) -> list[ExecutionBackendSummary]:
        """List non-deleted execution backends for one accessible organization."""
        await self._require_admin_membership(
            session,
            organization_id=organization_id,
            user_id=user_id,
        )
        result = await session.execute(
            select(ExecutionBackend)
            .where(
                ExecutionBackend.organization_id == organization_id,
                ExecutionBackend.deleted_at.is_(None),
            )
            .order_by(
                ExecutionBackend.created_at.asc(),
                ExecutionBackend.id.asc(),
            )
        )
        return [self._build_summary(record) for record in result.scalars()]

    async def create_execution_backend(
        self,
        session: AsyncSession,
        organization_id: str,
        request: CreateExecutionBackendRequest,
        *,
        user_id: str,
    ) -> ExecutionBackendSummary:
        """Create one immutable encrypted execution backend."""
        await self._require_admin_membership(
            session,
            organization_id=organization_id,
            user_id=user_id,
        )
        await self._control_plane.validate_create_request(request)

        now = datetime.now(tz=UTC)
        normalized_name = request.name.strip()
        config_json = _serialize_execution_backend_config(request)
        record = ExecutionBackend(
            id=generate_prefixed_id("execb"),
            organization_id=organization_id,
            name=normalized_name,
            provider=request.provider,
            status=ExecutionBackendStatus.READY,
            status_reason=None,
            ciphertext=await self._cipher.encrypt(config_json),
            kms_key_name=self._cipher.key_name,
            config_fingerprint=_value_fingerprint(config_json),
            created_by_user_id=user_id,
            updated_by_user_id=user_id,
            created_at=now,
            updated_at=now,
            last_validated_at=now,
            last_used_at=None,
            deleted_at=None,
        )
        session.add(record)
        await session.commit()
        return self._build_summary(record)

    async def get_execution_backend(
        self,
        session: AsyncSession,
        organization_id: str,
        execution_backend_id: str,
        *,
        user_id: str,
    ) -> ExecutionBackendSummary:
        """Get one non-deleted execution backend for an accessible organization."""
        await self._require_admin_membership(
            session,
            organization_id=organization_id,
            user_id=user_id,
        )
        record = await self._get_execution_backend(
            session,
            organization_id=organization_id,
            execution_backend_id=execution_backend_id,
            include_deleted=False,
        )
        return self._build_summary(record)

    async def delete_execution_backend(
        self,
        session: AsyncSession,
        organization_id: str,
        execution_backend_id: str,
        *,
        user_id: str,
    ) -> ExecutionBackendSummary:
        """Soft-delete one execution backend while preserving pinned references."""
        await self._require_admin_membership(
            session,
            organization_id=organization_id,
            user_id=user_id,
        )
        record = await self._get_execution_backend(
            session,
            organization_id=organization_id,
            execution_backend_id=execution_backend_id,
            include_deleted=True,
        )
        if record.deleted_at is None:
            now = datetime.now(tz=UTC)
            record.deleted_at = now
            record.updated_at = now
            record.updated_by_user_id = user_id
            await session.commit()
        return self._build_summary(record)

    async def get_runtime_backend(
        self,
        session: AsyncSession,
        execution_backend_id: str,
    ) -> StoredExecutionBackend:
        """Resolve a backend for internal runtime use, including soft-deleted rows."""
        record = await session.get(ExecutionBackend, execution_backend_id)
        if record is None:
            raise ExecutionBackendNotFoundError(
                f"Unknown execution backend {execution_backend_id!r}."
            )
        if record.status is not ExecutionBackendStatus.READY:
            raise ExecutionBackendNotFoundError(
                f"Execution backend {execution_backend_id!r} is not ready."
            )

        now = datetime.now(tz=UTC)
        record.last_used_at = now
        await session.commit()
        plaintext = await self._cipher.decrypt(
            record.ciphertext,
            key_name=record.kms_key_name,
        )
        try:
            config_json = json.loads(plaintext)
        except json.JSONDecodeError as exc:
            raise RuntimeError(
                f"Execution backend {execution_backend_id!r} stored invalid config."
            ) from exc
        if not isinstance(config_json, dict):
            raise RuntimeError(
                f"Execution backend {execution_backend_id!r} stored non-object config."
            )
        return StoredExecutionBackend(
            id=record.id,
            provider=record.provider,
            status=record.status,
            config_json=config_json,
        )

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

    async def _get_execution_backend(
        self,
        session: AsyncSession,
        *,
        organization_id: str,
        execution_backend_id: str,
        include_deleted: bool,
    ) -> ExecutionBackend:
        result = await session.execute(
            select(ExecutionBackend).where(
                ExecutionBackend.organization_id == organization_id,
                ExecutionBackend.id == execution_backend_id,
            )
        )
        record = result.scalar_one_or_none()
        if record is None or (record.deleted_at is not None and not include_deleted):
            raise ExecutionBackendNotFoundError(
                f"Unknown execution backend {execution_backend_id!r}."
            )
        return record

    @staticmethod
    def _build_summary(record: ExecutionBackend) -> ExecutionBackendSummary:
        return ExecutionBackendSummary(
            id=record.id,
            name=record.name,
            provider=record.provider,
            status=record.status,
            status_reason=record.status_reason,
            created_by_user_id=record.created_by_user_id,
            updated_by_user_id=record.updated_by_user_id,
            created_at=_normalize_utc(record.created_at),
            updated_at=_normalize_utc(record.updated_at),
            last_validated_at=_normalize_utc(record.last_validated_at),
            last_used_at=_normalize_utc(record.last_used_at),
            deleted_at=_normalize_utc(record.deleted_at),
        )


def _serialize_execution_backend_config(request: CreateExecutionBackendRequest) -> str:
    return json.dumps(
        request.config.to_stored_object(),
        sort_keys=True,
        separators=(",", ":"),
    )


def _normalize_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value


def _value_fingerprint(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()
