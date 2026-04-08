"""Runtime environment preparation for session execution."""

from __future__ import annotations

import asyncio
import base64
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from google.cloud import kms
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agent_host.application import (
    CredentialCipher,
    RuntimeEnvironmentResolutionError,
    normalize_environment_variable_name,
)
from agent_host.contracts import MessageResponse
from agent_host.db import OrganizationCredential, Session, Version


@dataclass(frozen=True, slots=True)
class ExecutionContext:
    """Message plus prepared runtime environment."""

    message: MessageResponse
    environment: Mapping[str, str]


class InsecureTestCredentialCipher:
    """Deterministic non-KMS cipher used only in test environments."""

    def __init__(self, key_name: str = "test-kms://local") -> None:
        self._key_name = key_name

    @property
    def key_name(self) -> str:
        return self._key_name

    async def encrypt(self, plaintext: str) -> str:
        return base64.b64encode(plaintext.encode("utf-8")).decode("ascii")

    async def decrypt(self, ciphertext: str, *, key_name: str) -> str:
        del key_name
        return base64.b64decode(ciphertext.encode("ascii")).decode("utf-8")


class GoogleKmsCredentialCipher:
    """Cloud KMS-backed credential encryption for runtime services."""

    def __init__(
        self,
        key_name: str,
        *,
        client: kms.KeyManagementServiceClient | None = None,
    ) -> None:
        self._key_name = key_name
        self._client = client or kms.KeyManagementServiceClient()

    @property
    def key_name(self) -> str:
        return self._key_name

    async def encrypt(self, plaintext: str) -> str:
        return await asyncio.to_thread(self._encrypt_blocking, plaintext)

    async def decrypt(self, ciphertext: str, *, key_name: str) -> str:
        return await asyncio.to_thread(self._decrypt_blocking, ciphertext, key_name)

    def _encrypt_blocking(self, plaintext: str) -> str:
        response = self._client.encrypt(
            request={
                "name": self._key_name,
                "plaintext": plaintext.encode("utf-8"),
            }
        )
        return base64.b64encode(bytes(response.ciphertext)).decode("ascii")

    def _decrypt_blocking(self, ciphertext: str, key_name: str) -> str:
        response = self._client.decrypt(
            request={
                "name": key_name,
                "ciphertext": base64.b64decode(ciphertext.encode("ascii")),
            }
        )
        return bytes(response.plaintext).decode("utf-8")


class SessionRuntimeEnvironmentResolver:
    """Build the runtime environment for one session-pinned execution."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        cipher: CredentialCipher,
    ) -> None:
        self._session_factory = session_factory
        self._cipher = cipher

    async def build_for_session(self, session_id: str) -> dict[str, str]:
        """Resolve manifest env plus decrypted credentials for one session."""
        async with self._session_factory() as session:
            session_record = await session.get(Session, session_id)
            if session_record is None:
                raise RuntimeEnvironmentResolutionError(
                    f"Unknown session {session_id!r}."
                )
            version = await session.get(Version, session_record.version_id)
            if version is None:
                raise RuntimeEnvironmentResolutionError(
                    f"Session {session_id!r} is pinned to a missing version."
                )

            manifest = version.manifest_json
            env_values = _extract_manifest_env(manifest)
            secret_names = _extract_manifest_secrets(manifest)

            overlap = sorted(set(env_values) & set(secret_names))
            if overlap:
                raise RuntimeEnvironmentResolutionError(
                    "Agent version declares overlapping env and secret names: "
                    + ", ".join(overlap)
                )
            if not secret_names:
                return env_values

            result = await session.execute(
                select(OrganizationCredential).where(
                    OrganizationCredential.organization_id
                    == session_record.organization_id,
                    OrganizationCredential.name.in_(secret_names),
                    OrganizationCredential.deleted_at.is_(None),
                )
            )
            records = {record.name: record for record in result.scalars()}
            missing = [name for name in secret_names if name not in records]
            if missing:
                raise RuntimeEnvironmentResolutionError(
                    "Missing credentials for this organization: " + ", ".join(missing)
                )

            decrypted: dict[str, str] = {}
            for name in secret_names:
                record = records[name]
                decrypted[name] = await self._cipher.decrypt(
                    record.ciphertext,
                    key_name=record.kms_key_name,
                )

            now = datetime.now(tz=UTC)
            for record in records.values():
                record.last_used_at = now
            await session.commit()

        environment = dict(env_values)
        environment.update(decrypted)
        return environment


def _extract_manifest_env(manifest: Mapping[str, Any]) -> dict[str, str]:
    raw_env = manifest.get("env")
    if raw_env is None:
        return {}
    if not isinstance(raw_env, Mapping):
        raise RuntimeEnvironmentResolutionError(
            "Agent version manifest env must be a mapping."
        )

    resolved: dict[str, str] = {}
    for raw_name, raw_value in raw_env.items():
        if not isinstance(raw_name, str):
            raise RuntimeEnvironmentResolutionError(
                "Agent version manifest env keys must be strings."
            )
        name = normalize_environment_variable_name(raw_name)
        if not isinstance(raw_value, str):
            raise RuntimeEnvironmentResolutionError(
                f"Agent version manifest env value for {name!r} must be a string."
            )
        resolved[name] = raw_value
    return resolved


def _extract_manifest_secrets(manifest: Mapping[str, Any]) -> list[str]:
    raw_secrets = manifest.get("secrets")
    if raw_secrets is None:
        return []
    if not isinstance(raw_secrets, list):
        raise RuntimeEnvironmentResolutionError(
            "Agent version manifest secrets must be a list."
        )

    resolved: list[str] = []
    seen: set[str] = set()
    for raw_name in raw_secrets:
        if not isinstance(raw_name, str):
            raise RuntimeEnvironmentResolutionError(
                "Agent version manifest secret names must be strings."
            )
        name = normalize_environment_variable_name(raw_name)
        if name in seen:
            raise RuntimeEnvironmentResolutionError(
                f"Agent version declares duplicate secret name {name!r}."
            )
        seen.add(name)
        resolved.append(name)
    return resolved
