"""Runtime environment preparation for session execution."""

from __future__ import annotations

import asyncio
import base64
from dataclasses import dataclass

from google.cloud import kms
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agent_host.application import (
    CredentialCipher,
    OrganizationCredentialNotFoundError,
    RuntimeEnvironmentResolutionError,
)
from agent_host.contracts import (
    ROUTING_INTERNAL_TOKEN_CREDENTIAL_NAME,
    SESSION_LLM_API_KEY_OVERRIDE_SECRET_NAME,
    AgentManifest,
    read_model_backend,
)
from agent_host.contracts.managed_llm import managed_llm_credential_for
from agent_host.db import Session, SessionSecret, Version

from ..managed_keys import (
    ManagedCredentialResolver,
    ResolvedCredential,
)
from ..organization_credentials import OrganizationCredentialResolver


@dataclass(frozen=True, slots=True)
class _ResolvedRuntimeCredential:
    """Runtime-only LLM credential plus provenance."""

    name: str
    value: str
    managed: bool
    routing_router_id: str | None = None
    routing_organization_id: str | None = None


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
        credential_cipher: CredentialCipher,
        routing_internal_token: str | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._credential_resolver = credential_resolver
        self._credential_cipher = credential_cipher
        self._routing_internal_token = _optional_secret(routing_internal_token)

    async def build_sandbox_environment(self, session_id: str) -> dict[str, str]:
        """Resolve sandbox env plus decrypted sandbox secrets for one session.

        Session runtime secrets are included except for LLM provider keys,
        which belong only to the provider-call path.
        """
        (
            organization_id,
            manifest,
            runtime_secrets,
            _llm_id,
            _runtime_metadata,
        ) = await self._load_session_context(session_id)
        env_values = {} if manifest.sandbox is None else dict(manifest.sandbox.env)
        sandbox_secrets = () if manifest.sandbox is None else manifest.sandbox.secrets
        llm_api_key_secrets = {
            option.api_key_secret
            for option in (
                () if manifest.llm is None else manifest.llm.options.values()
            )
            if option.api_key_secret is not None
        }
        sandbox_env_secrets = tuple(
            name
            for name in sandbox_secrets
            if name
            not in {
                SESSION_LLM_API_KEY_OVERRIDE_SECRET_NAME,
                *llm_api_key_secrets,
            }
        )
        unresolved_sandbox_secrets = [
            name for name in sandbox_env_secrets if name not in runtime_secrets
        ]

        if unresolved_sandbox_secrets:
            try:
                resolved_credentials = await _resolve_explicit_many(
                    self._credential_resolver,
                    organization_id,
                    unresolved_sandbox_secrets,
                    touch_last_used=True,
                )
            except (OrganizationCredentialNotFoundError, ValueError) as exc:
                raise RuntimeEnvironmentResolutionError(str(exc)) from exc

            env_values.update(
                {
                    name: resolved_credentials[name].value
                    for name in unresolved_sandbox_secrets
                }
            )

        sandbox_runtime_secrets = dict(runtime_secrets)
        for secret_name in llm_api_key_secrets:
            sandbox_runtime_secrets.pop(secret_name, None)
        sandbox_runtime_secrets.pop(SESSION_LLM_API_KEY_OVERRIDE_SECRET_NAME, None)

        env_values.update(sandbox_runtime_secrets)
        return env_values

    async def resolve_llm_api_key(self, session_id: str) -> str:
        """Resolve the LLM provider API key value for one session."""
        resolved = await self.resolve_llm_credential(session_id)
        return resolved.value

    async def resolve_llm_credential(
        self, session_id: str
    ) -> _ResolvedRuntimeCredential:
        """Resolve the LLM provider API key plus managed/user provenance."""
        (
            organization_id,
            manifest,
            runtime_secrets,
            llm_id,
            runtime_metadata,
        ) = await self._load_session_context(session_id)
        try:
            model_backend = read_model_backend(runtime_metadata)
        except ValueError as exc:
            raise RuntimeEnvironmentResolutionError(str(exc)) from exc
        if model_backend.kind == "router":
            if self._routing_internal_token is None:
                raise RuntimeEnvironmentResolutionError(
                    "DARI_ROUTING_INTERNAL_TOKEN is required for router-backed agents."
                )
            return _ResolvedRuntimeCredential(
                name=ROUTING_INTERNAL_TOKEN_CREDENTIAL_NAME,
                value=self._routing_internal_token,
                managed=True,
                routing_router_id=model_backend.router_id,
                routing_organization_id=organization_id,
            )
        if manifest.llm is None:
            raise RuntimeEnvironmentResolutionError("manifest.llm is required.")
        llm = manifest.llm.resolve_option(llm_id)

        try:
            if SESSION_LLM_API_KEY_OVERRIDE_SECRET_NAME in runtime_secrets:
                credential = ResolvedCredential(
                    name=SESSION_LLM_API_KEY_OVERRIDE_SECRET_NAME,
                    value=runtime_secrets[SESSION_LLM_API_KEY_OVERRIDE_SECRET_NAME],
                    managed=False,
                )
            elif llm.api_key_secret is None:
                if llm.base_url is not None:
                    raise RuntimeEnvironmentResolutionError(
                        f"LLM option {llm.id!r} uses a custom base_url and requires a session LLM API key."
                    )
                managed_credential = managed_llm_credential_for(llm.provider, llm.model)
                value = _managed_key_for(
                    self._credential_resolver, managed_credential.name
                )
                if value is None:
                    raise RuntimeEnvironmentResolutionError(
                        "manifest.llm.api_key_secret is omitted, but managed "
                        f"{managed_credential.provider_label} credentials are not configured."
                    )
                credential = ResolvedCredential(
                    name=managed_credential.name,
                    value=value,
                    managed=True,
                )
            elif llm.api_key_secret in runtime_secrets:
                credential = ResolvedCredential(
                    name=llm.api_key_secret,
                    value=runtime_secrets[llm.api_key_secret],
                    managed=False,
                )
            else:
                credential = await _resolve_explicit_one(
                    self._credential_resolver,
                    organization_id,
                    llm.api_key_secret,
                    touch_last_used=True,
                )
        except (OrganizationCredentialNotFoundError, ValueError) as exc:
            raise RuntimeEnvironmentResolutionError(str(exc)) from exc
        return _ResolvedRuntimeCredential(
            name=credential.name,
            value=credential.value,
            managed=credential.managed,
        )

    async def _load_session_context(
        self, session_id: str
    ) -> tuple[str, AgentManifest, dict[str, str], str | None, dict | None]:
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
            return (
                session_record.organization_id,
                _load_manifest(version),
                await self._load_session_secrets(session, session_id),
                session_record.llm_id,
                version.runtime_metadata_json,
            )

    async def _load_session_secrets(
        self,
        session: AsyncSession,
        session_id: str,
    ) -> dict[str, str]:
        result = await session.execute(
            select(SessionSecret).where(SessionSecret.session_id == session_id)
        )
        records = list(result.scalars())
        return {
            record.name: await self._credential_cipher.decrypt(
                record.ciphertext,
                key_name=record.kms_key_name,
            )
            for record in records
        }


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


def _optional_secret(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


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
