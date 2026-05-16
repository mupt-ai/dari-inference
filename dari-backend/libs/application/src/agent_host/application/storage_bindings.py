"""Application services for organization storage binding management."""

from __future__ import annotations

from datetime import UTC, datetime
import json
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.contracts import (
    CreateStorageBindingRequest,
    StorageBindingSummary,
)
from agent_host.db import StorageBinding
from agent_host.domain import generate_prefixed_id

from agent_host.contracts.helpers.datetimes import normalize_utc
from .errors import (
    OrganizationCredentialNotFoundError,
    StorageBindingNotFoundError,
    StorageBindingValidationError,
)
from .organizations import _require_admin_membership


class _OrganizationCredentialResolver(Protocol):
    async def resolve_one(
        self,
        organization_id: str,
        name: str,
        *,
        touch_last_used: bool = True,
    ): ...


async def validate_storage_binding_service_account_key_credential(
    *,
    credential_resolver: _OrganizationCredentialResolver,
    organization_id: str,
    credential_name: str,
) -> None:
    """Validate one referenced storage-binding service-account key credential."""
    try:
        resolved = await credential_resolver.resolve_one(
            organization_id,
            credential_name,
            touch_last_used=False,
        )
    except (OrganizationCredentialNotFoundError, ValueError) as exc:
        raise StorageBindingValidationError(str(exc)) from exc

    try:
        parsed = json.loads(resolved.value)
    except json.JSONDecodeError as exc:
        raise StorageBindingValidationError(
            "Storage binding service account key credential must contain valid JSON."
        ) from exc
    if not isinstance(parsed, dict):
        raise StorageBindingValidationError(
            "Storage binding service account key credential must contain a JSON object."
        )
    required_fields = ("client_email", "private_key", "type")
    missing = [
        field
        for field in required_fields
        if not isinstance(parsed.get(field), str) or not parsed[field].strip()
    ]
    if missing:
        raise StorageBindingValidationError(
            "Storage binding service account key credential is missing required fields: "
            + ", ".join(missing)
            + "."
        )


class StorageBindingService:
    """Store and manage org-scoped customer storage bindings."""

    def __init__(
        self,
        *,
        credential_resolver: _OrganizationCredentialResolver,
    ) -> None:
        self._credential_resolver = credential_resolver

    async def list_storage_bindings(
        self,
        session: AsyncSession,
        organization_id: str,
        *,
        user_id: str,
    ) -> list[StorageBindingSummary]:
        """List non-deleted storage bindings for one accessible organization."""
        await _require_admin_membership(
            session,
            organization_id=organization_id,
            user_id=user_id,
        )
        result = await session.execute(
            select(StorageBinding)
            .where(
                StorageBinding.organization_id == organization_id,
                StorageBinding.deleted_at.is_(None),
            )
            .order_by(
                StorageBinding.created_at.asc(),
                StorageBinding.id.asc(),
            )
        )
        return [self._build_summary(record) for record in result.scalars()]

    async def create_storage_binding(
        self,
        session: AsyncSession,
        organization_id: str,
        request: CreateStorageBindingRequest,
        *,
        user_id: str,
    ) -> StorageBindingSummary:
        """Create one immutable org-scoped storage binding."""
        await _require_admin_membership(
            session,
            organization_id=organization_id,
            user_id=user_id,
        )
        await self._validate_service_account_key_credential(
            organization_id=organization_id,
            credential_name=request.service_account_key_credential_name,
        )

        now = datetime.now(tz=UTC)
        record = StorageBinding(
            id=generate_prefixed_id("stb"),
            organization_id=organization_id,
            provider=request.provider,
            name=request.name,
            bucket=request.bucket,
            base_prefix=request.base_prefix,
            service_account_key_credential_name=(
                request.service_account_key_credential_name
            ),
            created_by_user_id=user_id,
            updated_by_user_id=user_id,
            created_at=now,
            updated_at=now,
            deleted_at=None,
        )
        session.add(record)
        await session.commit()
        return self._build_summary(record)

    async def get_storage_binding(
        self,
        session: AsyncSession,
        organization_id: str,
        storage_binding_id: str,
        *,
        user_id: str,
    ) -> StorageBindingSummary:
        """Get one non-deleted storage binding for an accessible organization."""
        await _require_admin_membership(
            session,
            organization_id=organization_id,
            user_id=user_id,
        )
        record = await self._get_storage_binding(
            session,
            organization_id=organization_id,
            storage_binding_id=storage_binding_id,
            include_deleted=False,
        )
        return self._build_summary(record)

    async def delete_storage_binding(
        self,
        session: AsyncSession,
        organization_id: str,
        storage_binding_id: str,
        *,
        user_id: str,
    ) -> StorageBindingSummary:
        """Soft-delete one storage binding."""
        await _require_admin_membership(
            session,
            organization_id=organization_id,
            user_id=user_id,
        )
        record = await self._get_storage_binding(
            session,
            organization_id=organization_id,
            storage_binding_id=storage_binding_id,
            include_deleted=True,
        )
        if record.deleted_at is None:
            now = datetime.now(tz=UTC)
            record.deleted_at = now
            record.updated_at = now
            record.updated_by_user_id = user_id
            await session.commit()
        return self._build_summary(record)

    async def _validate_service_account_key_credential(
        self,
        *,
        organization_id: str,
        credential_name: str,
    ) -> None:
        await validate_storage_binding_service_account_key_credential(
            credential_resolver=self._credential_resolver,
            organization_id=organization_id,
            credential_name=credential_name,
        )

    async def _get_storage_binding(
        self,
        session: AsyncSession,
        *,
        organization_id: str,
        storage_binding_id: str,
        include_deleted: bool,
    ) -> StorageBinding:
        result = await session.execute(
            select(StorageBinding).where(
                StorageBinding.organization_id == organization_id,
                StorageBinding.id == storage_binding_id,
            )
        )
        record = result.scalar_one_or_none()
        if record is None or (record.deleted_at is not None and not include_deleted):
            raise StorageBindingNotFoundError(
                f"Unknown storage binding {storage_binding_id!r}."
            )
        return record

    @staticmethod
    def _build_summary(record: StorageBinding) -> StorageBindingSummary:
        return StorageBindingSummary(
            id=record.id,
            name=record.name,
            provider=record.provider,
            bucket=record.bucket,
            base_prefix=record.base_prefix,
            service_account_key_credential_name=(
                record.service_account_key_credential_name
            ),
            created_by_user_id=record.created_by_user_id,
            updated_by_user_id=record.updated_by_user_id,
            created_at=normalize_utc(record.created_at),
            updated_at=normalize_utc(record.updated_at),
            deleted_at=normalize_utc(record.deleted_at),
        )
