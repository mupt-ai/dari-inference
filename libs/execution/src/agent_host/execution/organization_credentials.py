"""Execution-layer resolution of organization-scoped credentials."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agent_host.application import (
    CredentialCipher,
    OrganizationCredentialNotFoundError,
    StoredOrganizationCredential,
    normalize_environment_variable_name,
)
from agent_host.db import OrganizationCredential


class OrganizationCredentialResolver:
    """Resolve encrypted organization credentials for runtime use."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        cipher: CredentialCipher,
    ) -> None:
        self._session_factory = session_factory
        self._cipher = cipher

    async def resolve_one(
        self,
        organization_id: str,
        name: str,
        *,
        touch_last_used: bool = True,
    ) -> StoredOrganizationCredential:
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
    ) -> dict[str, StoredOrganizationCredential]:
        """Resolve many org credentials, touching last-used only after full success."""
        normalized_names = [normalize_environment_variable_name(name) for name in names]
        unique_names = list(dict.fromkeys(normalized_names))
        if not unique_names:
            return {}

        async with self._session_factory() as session:
            result = await session.execute(
                select(OrganizationCredential).where(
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

            resolved: dict[str, StoredOrganizationCredential] = {}
            for name in unique_names:
                record = records[name]
                resolved[name] = StoredOrganizationCredential(
                    name=name,
                    value=await self._cipher.decrypt(
                        record.ciphertext,
                        key_name=record.kms_key_name,
                    ),
                )

            if touch_last_used:
                now = datetime.now(tz=UTC)
                for name in unique_names:
                    records[name].last_used_at = now
                await session.commit()

        return resolved
