"""Runtime environment preparation for session execution."""

from __future__ import annotations

import asyncio
import base64

from google.cloud import kms
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agent_host.application import (
    OrganizationCredentialNotFoundError,
    RuntimeEnvironmentResolutionError,
)
from agent_host.contracts import AgentManifest
from agent_host.db import Session, Version

from ..organization_credentials import OrganizationCredentialResolver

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
        credential_resolver: OrganizationCredentialResolver,
    ) -> None:
        self._session_factory = session_factory
        self._credential_resolver = credential_resolver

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
            organization_id = session_record.organization_id
            if not secret_names:
                return env_values

        try:
            resolved_credentials = await self._credential_resolver.resolve_many(
                organization_id,
                secret_names,
                touch_last_used=True,
            )
        except (OrganizationCredentialNotFoundError, ValueError) as exc:
            raise RuntimeEnvironmentResolutionError(str(exc)) from exc

        environment = dict(env_values)
        environment.update(
            {name: resolved_credentials[name].value for name in manifest.secrets}
        )
        if llm_api_key_secret is not None:
            environment[_OPENAI_API_KEY_NAME] = resolved_credentials[
                llm_api_key_secret
            ].value
        return environment


def _load_manifest(version: Version) -> AgentManifest:
    try:
        return AgentManifest.from_stored_object(version.manifest_json)
    except ValueError as exc:
        raise RuntimeEnvironmentResolutionError(str(exc)) from exc
