"""Dari-managed API-key fallbacks for well-known credential slots.

Routers without user-supplied provider credentials fall back to
platform-managed OpenAI, Anthropic, Fireworks, Meta, and xAI keys. Cost for every
managed call is tracked separately and attributed back to the user via the
`cost_events` table.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

from agent_host.application import normalize_environment_variable_name
from agent_host.contracts.managed_llm import (
    MANAGED_ANTHROPIC_CREDENTIAL_NAME,
    MANAGED_FIREWORKS_CREDENTIAL_NAME,
    MANAGED_META_CREDENTIAL_NAME,
    MANAGED_OPENAI_CREDENTIAL_NAME,
    MANAGED_XAI_CREDENTIAL_NAME,
)


@dataclass(frozen=True, slots=True)
class ManagedKeyConfig:
    """Platform-managed keys the runtime can use as a fallback."""

    fireworks_api_key: str | None = None
    openai_api_key: str | None = None
    anthropic_api_key: str | None = None
    meta_ai_api_key: str | None = None
    xai_api_key: str | None = None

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
        object.__setattr__(self, "xai_api_key", _strip_or_none(self.xai_api_key))

    @classmethod
    def from_env(cls) -> ManagedKeyConfig:
        """Read managed keys from the canonical env vars."""
        return cls(
            fireworks_api_key=_strip_or_none(os.environ.get("FIREWORKS_API_KEY")),
            openai_api_key=_strip_or_none(os.environ.get("OPENAI_API_KEY")),
            anthropic_api_key=_strip_or_none(os.environ.get("ANTHROPIC_API_KEY")),
            meta_ai_api_key=_strip_or_none(os.environ.get("META_AI_API_KEY")),
            xai_api_key=_strip_or_none(os.environ.get("XAI_API_KEY")),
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
        if normalized == MANAGED_XAI_CREDENTIAL_NAME:
            return self.xai_api_key
        return None


def _strip_or_none(value: str | None) -> str | None:
    if value is None:
        return None
    trimmed = value.strip()
    return trimmed or None
