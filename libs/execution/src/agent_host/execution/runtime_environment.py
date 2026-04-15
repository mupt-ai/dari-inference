"""Runtime environment preparation for session execution."""

from __future__ import annotations

import asyncio
import base64
from datetime import UTC, datetime

from google.cloud import kms
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agent_host.application import (
    CredentialCipher,
    RuntimeEnvironmentResolutionError,
)
from agent_host.contracts import AgentManifest
from agent_host.db import OrganizationCredential, Session, Version

_OPENAI_API_KEY_NAME = "OPENAI_API_KEY"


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
        client: kms.KeyManagementServiceClient,
    ) -> None:
        self._key_name = key_name
        self._client = client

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

            manifest = _load_manifest(version)
            env_values = dict(manifest.env)
            secret_names = list(manifest.secrets)
            llm_api_key_secret = (
                None if manifest.llm is None else manifest.llm.api_key_secret
            )
            if llm_api_key_secret is not None:
                secret_names.append(llm_api_key_secret)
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
            for name in manifest.secrets:
                record = records[name]
                decrypted[name] = await self._cipher.decrypt(
                    record.ciphertext,
                    key_name=record.kms_key_name,
                )
            if llm_api_key_secret is not None:
                llm_record = records[llm_api_key_secret]
                decrypted[_OPENAI_API_KEY_NAME] = await self._cipher.decrypt(
                    llm_record.ciphertext,
                    key_name=llm_record.kms_key_name,
                )

            now = datetime.now(tz=UTC)
            for record in records.values():
                record.last_used_at = now
            await session.commit()

        environment = dict(env_values)
        environment.update(decrypted)
        return environment


def _load_manifest(version: Version) -> AgentManifest:
    try:
        return AgentManifest.from_stored_object(version.manifest_json)
    except ValueError as exc:
        raise RuntimeEnvironmentResolutionError(str(exc)) from exc
