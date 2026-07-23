"""Dari-managed API-key fallbacks for well-known credential slots.

When a user deploys an agent without uploading their own provider credentials,
the runtime falls back to platform-managed OpenAI, Anthropic, Fireworks, and
E2B keys so the first-run experience stays `dari deploy` → working hosted agent
with no external signup. Cost for every managed call is tracked separately and
attributed back to the user via the `cost_events` table.
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import Sequence
from dataclasses import dataclass

from agent_host.application import (
    OrganizationCredentialNotFoundError,
    normalize_environment_variable_name,
)
from agent_host.contracts.managed_llm import (
    MANAGED_ANTHROPIC_CREDENTIAL_NAME,
    MANAGED_FIREWORKS_CREDENTIAL_NAME,
    MANAGED_META_CREDENTIAL_NAME,
    MANAGED_OPENAI_CREDENTIAL_NAME,
)
from agent_host.domain import ExecutionBackendProvider

from .organization_credentials import OrganizationCredentialResolver


MANAGED_E2B_CREDENTIAL_NAME = "E2B_API_KEY"
MANAGED_MODAL_CREDENTIAL_NAME = "MODAL_TOKEN"


_MANAGED_SANDBOX_CREDENTIAL_NAMES = {
    ExecutionBackendProvider.E2B: MANAGED_E2B_CREDENTIAL_NAME,
    ExecutionBackendProvider.MODAL: MANAGED_MODAL_CREDENTIAL_NAME,
}
_MANAGED_SANDBOX_PROVIDER_LABELS = {
    ExecutionBackendProvider.E2B: "E2B",
    ExecutionBackendProvider.MODAL: "Modal",
}


def managed_sandbox_credential_name(provider: ExecutionBackendProvider) -> str:
    try:
        return _MANAGED_SANDBOX_CREDENTIAL_NAMES[provider]
    except KeyError as exc:
        raise ValueError(
            f"Manifest sandbox provider {provider.value!r} is not supported yet."
        ) from exc


def missing_managed_sandbox_credential_message(
    provider: ExecutionBackendProvider,
) -> str:
    managed_sandbox_credential_name(provider)
    provider_label = _MANAGED_SANDBOX_PROVIDER_LABELS[provider]
    return (
        "manifest.sandbox.provider_api_key_secret is omitted, but managed "
        f"{provider_label} credentials are not configured."
    )


@dataclass(frozen=True, slots=True)
class ManagedKeyConfig:
    """Platform-managed keys the runtime can use as a fallback."""

    fireworks_api_key: str | None = None
    openai_api_key: str | None = None
    anthropic_api_key: str | None = None
    meta_ai_api_key: str | None = None
    e2b_api_key: str | None = None
    modal_token: str | None = None

    def __post_init__(self) -> None:
        """Normalize empty settings values so they do not count as configured keys."""
        object.__setattr__(
            self, "fireworks_api_key", _strip_or_none(self.fireworks_api_key)
        )
        object.__setattr__(self, "openai_api_key", _strip_or_none(self.openai_api_key))
        object.__setattr__(
            self, "anthropic_api_key", _strip_or_none(self.anthropic_api_key)
        )
        object.__setattr__(
            self, "meta_ai_api_key", _strip_or_none(self.meta_ai_api_key)
        )
        object.__setattr__(self, "e2b_api_key", _strip_or_none(self.e2b_api_key))
        object.__setattr__(self, "modal_token", _strip_or_none(self.modal_token))

    @classmethod
    def from_env(cls) -> ManagedKeyConfig:
        """Read managed keys from the canonical env vars."""
        return cls(
            fireworks_api_key=_strip_or_none(os.environ.get("FIREWORKS_API_KEY")),
            openai_api_key=_strip_or_none(os.environ.get("OPENAI_API_KEY")),
            anthropic_api_key=_strip_or_none(os.environ.get("ANTHROPIC_API_KEY")),
            meta_ai_api_key=_strip_or_none(os.environ.get("META_AI_API_KEY")),
            e2b_api_key=_strip_or_none(os.environ.get("E2B_API_KEY")),
            modal_token=_strip_or_none(os.environ.get("MODAL_TOKEN")),
        )

    def managed_key_for(self, name: str) -> str | None:
        """Return the managed key matching one well-known credential slot."""
        normalized = normalize_environment_variable_name(name)
        if normalized == MANAGED_FIREWORKS_CREDENTIAL_NAME:
            return self.fireworks_api_key
        if normalized == MANAGED_OPENAI_CREDENTIAL_NAME:
            return self.openai_api_key
        if normalized == MANAGED_ANTHROPIC_CREDENTIAL_NAME:
            return self.anthropic_api_key
        if normalized == MANAGED_META_CREDENTIAL_NAME:
            return self.meta_ai_api_key
        if normalized == MANAGED_E2B_CREDENTIAL_NAME:
            return self.e2b_api_key
        if normalized == MANAGED_MODAL_CREDENTIAL_NAME:
            return self.modal_token
        return None


@dataclass(frozen=True, slots=True)
class ResolvedCredential:
    """One resolved credential plus provenance of how it was filled."""

    name: str
    value: str
    managed: bool


class ManagedCredentialResolver:
    """Resolve org credentials, falling back to managed keys for known slots.

    Thin wrapper around `OrganizationCredentialResolver` so every runtime
    call site gets the same fallback policy without each one re-implementing
    the "is this a managed slot?" branch.
    """

    def __init__(
        self,
        organization_resolver: OrganizationCredentialResolver,
        managed_keys: ManagedKeyConfig,
    ) -> None:
        self._organization_resolver = organization_resolver
        self._managed_keys = managed_keys

    def managed_key_for(self, name: str) -> str | None:
        """Return a configured managed key for one well-known slot, if any."""
        return self._managed_keys.managed_key_for(name)

    async def resolve_explicit_one(
        self,
        organization_id: str,
        name: str,
        *,
        touch_last_used: bool = True,
    ) -> ResolvedCredential:
        """Resolve an explicitly declared BYOK credential without fallback."""
        normalized = normalize_environment_variable_name(name)
        stored = await self._organization_resolver.resolve_one(
            organization_id,
            normalized,
            touch_last_used=touch_last_used,
        )
        return ResolvedCredential(
            name=stored.name,
            value=stored.value,
            managed=False,
        )

    async def resolve_one(
        self,
        organization_id: str,
        name: str,
        *,
        touch_last_used: bool = True,
    ) -> ResolvedCredential:
        """Resolve one credential with managed fallback."""
        normalized = normalize_environment_variable_name(name)
        try:
            return await self.resolve_explicit_one(
                organization_id,
                normalized,
                touch_last_used=touch_last_used,
            )
        except OrganizationCredentialNotFoundError:
            managed_value = self._managed_keys.managed_key_for(normalized)
            if managed_value is None:
                raise
            return ResolvedCredential(
                name=normalized,
                value=managed_value,
                managed=True,
            )

    async def resolve_explicit_many(
        self,
        organization_id: str,
        names: Sequence[str],
        *,
        touch_last_used: bool = True,
    ) -> dict[str, ResolvedCredential]:
        """Resolve explicitly declared BYOK credentials without fallback."""
        normalized_names = [normalize_environment_variable_name(name) for name in names]
        unique_names = list(dict.fromkeys(normalized_names))
        resolved = await self._organization_resolver.resolve_many(
            organization_id,
            unique_names,
            touch_last_used=touch_last_used,
        )
        return {
            name: ResolvedCredential(
                name=resolved[name].name,
                value=resolved[name].value,
                managed=False,
            )
            for name in unique_names
        }

    async def resolve_many(
        self,
        organization_id: str,
        names: Sequence[str],
        *,
        touch_last_used: bool = True,
    ) -> dict[str, ResolvedCredential]:
        """Resolve many credentials, filling managed slots after first miss."""
        normalized_names = [normalize_environment_variable_name(name) for name in names]
        unique_names = list(dict.fromkeys(normalized_names))
        if not unique_names:
            return {}

        # Optimistic path: one DB round-trip when every credential is stored
        # in the org table. Raises if any one is missing — even if only one
        # is, we re-resolve all of them per-name below so managed-key
        # fallback can fill in the gaps.
        try:
            resolved = await self._organization_resolver.resolve_many(
                organization_id,
                unique_names,
                touch_last_used=touch_last_used,
            )
            return {
                name: ResolvedCredential(
                    name=resolved[name].name,
                    value=resolved[name].value,
                    managed=False,
                )
                for name in unique_names
            }
        except OrganizationCredentialNotFoundError:
            pass

        # Fallback path: resolve each name in parallel so managed slots can
        # fill in. Each `resolve_one` opens its own DB session, so concurrency
        # is safe and N round-trips overlap into roughly one.
        resolved_credentials = await asyncio.gather(
            *(
                self.resolve_one(organization_id, name, touch_last_used=touch_last_used)
                for name in unique_names
            )
        )
        return dict(zip(unique_names, resolved_credentials, strict=True))


def _strip_or_none(value: str | None) -> str | None:
    if value is None:
        return None
    trimmed = value.strip()
    return trimmed or None
