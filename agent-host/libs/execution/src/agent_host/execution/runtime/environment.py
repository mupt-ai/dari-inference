"""Runtime environment preparation for session execution."""

from __future__ import annotations

import asyncio
import base64
from dataclasses import dataclass

from google.cloud import kms
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agent_host.application import (
    OrganizationCredentialNotFoundError,
    RuntimeEnvironmentResolutionError,
)
from agent_host.contracts import AgentManifest
from agent_host.db import Session, Version

from ..managed_keys import (
    MANAGED_OPENROUTER_CREDENTIAL_NAME,
    ManagedCredentialResolver,
    ResolvedCredential,
)
from ..organization_credentials import OrganizationCredentialResolver


@dataclass(frozen=True, slots=True)
class _ResolvedRuntimeCredential:
    """Runtime-only LLM credential plus provenance."""

    value: str
    managed: bool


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
        credential_resolver: ManagedCredentialResolver | OrganizationCredentialResolver,
    ) -> None:
        self._session_factory = session_factory
        self._credential_resolver = credential_resolver

    async def build_sandbox_environment(self, session_id: str) -> dict[str, str]:
        """Resolve sandbox env plus decrypted sandbox secrets for one session.

        The LLM provider key (``manifest.llm.api_key_secret``) is intentionally
        excluded; it belongs to the provider-call path and is fetched via
        ``resolve_llm_api_key``.
        """
        organization_id, manifest = await self._load_session_manifest(session_id)
        if manifest.sandbox is None:
            return {}
        env_values = dict(manifest.sandbox.env)
        sandbox_secrets = manifest.sandbox.secrets
        if not sandbox_secrets:
            return env_values

        try:
            resolved_credentials = await _resolve_explicit_many(
                self._credential_resolver,
                organization_id,
                list(sandbox_secrets),
                touch_last_used=True,
            )
        except (OrganizationCredentialNotFoundError, ValueError) as exc:
            raise RuntimeEnvironmentResolutionError(str(exc)) from exc

        env_values.update(
            {name: resolved_credentials[name].value for name in sandbox_secrets}
        )
        return env_values

    async def resolve_llm_api_key(self, session_id: str) -> str:
        """Resolve the LLM provider API key value for one session."""
        resolved = await self.resolve_llm_credential(session_id)
        return resolved.value

    async def resolve_llm_credential(
        self, session_id: str
    ) -> _ResolvedRuntimeCredential:
        """Resolve the LLM provider API key plus managed/user provenance."""
        organization_id, manifest = await self._load_session_manifest(session_id)
        if manifest.llm is None:
            raise RuntimeEnvironmentResolutionError(
                f"Session {session_id!r} has no llm configured in its manifest."
            )

        try:
            if manifest.llm.api_key_secret is None:
                value = _managed_key_for(
                    self._credential_resolver, MANAGED_OPENROUTER_CREDENTIAL_NAME
                )
                if value is None:
                    raise RuntimeEnvironmentResolutionError(
                        "manifest.llm.api_key_secret is omitted, but managed OpenRouter credentials are not configured."
                    )
                credential = ResolvedCredential(
                    name=MANAGED_OPENROUTER_CREDENTIAL_NAME,
                    value=value,
                    managed=True,
                )
            else:
                credential = await _resolve_explicit_one(
                    self._credential_resolver,
                    organization_id,
                    manifest.llm.api_key_secret,
                    touch_last_used=True,
                )
        except (OrganizationCredentialNotFoundError, ValueError) as exc:
            raise RuntimeEnvironmentResolutionError(str(exc)) from exc
        return _ResolvedRuntimeCredential(
            value=credential.value,
            managed=credential.managed,
        )

    async def _load_session_manifest(
        self, session_id: str
    ) -> tuple[str, AgentManifest]:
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
            return session_record.organization_id, _load_manifest(version)


async def _resolve_explicit_one(
    resolver: ManagedCredentialResolver | OrganizationCredentialResolver,
    organization_id: str,
    name: str,
    *,
    touch_last_used: bool,
):
    resolve_explicit_one = getattr(resolver, "resolve_explicit_one", None)
    if callable(resolve_explicit_one):
        return await resolve_explicit_one(
            organization_id, name, touch_last_used=touch_last_used
        )
    credential = await resolver.resolve_one(
        organization_id, name, touch_last_used=touch_last_used
    )
    return ResolvedCredential(
        name=credential.name, value=credential.value, managed=False
    )


async def _resolve_explicit_many(
    resolver: ManagedCredentialResolver | OrganizationCredentialResolver,
    organization_id: str,
    names: list[str],
    *,
    touch_last_used: bool,
):
    resolve_explicit_many = getattr(resolver, "resolve_explicit_many", None)
    if callable(resolve_explicit_many):
        return await resolve_explicit_many(
            organization_id, names, touch_last_used=touch_last_used
        )
    resolved = await resolver.resolve_many(
        organization_id, names, touch_last_used=touch_last_used
    )
    return {
        name: ResolvedCredential(
            name=credential.name, value=credential.value, managed=False
        )
        for name, credential in resolved.items()
    }


def _managed_key_for(
    resolver: ManagedCredentialResolver | OrganizationCredentialResolver,
    name: str,
) -> str | None:
    managed_key_for = getattr(resolver, "managed_key_for", None)
    value = managed_key_for(name) if callable(managed_key_for) else None
    if not isinstance(value, str) or not value.strip():
        return None
    return value.strip()


def _load_manifest(version: Version) -> AgentManifest:
    try:
        return AgentManifest.from_stored_object(version.manifest_json)
    except ValueError as exc:
        raise RuntimeEnvironmentResolutionError(str(exc)) from exc
