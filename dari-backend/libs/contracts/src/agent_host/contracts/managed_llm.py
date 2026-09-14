"""Managed LLM routing helpers shared across publish and runtime paths."""

from __future__ import annotations

from dataclasses import dataclass


MANAGED_FIREWORKS_CREDENTIAL_NAME = "FIREWORKS_API_KEY"
MANAGED_OPENAI_CREDENTIAL_NAME = "OPENAI_API_KEY"
MANAGED_ANTHROPIC_CREDENTIAL_NAME = "ANTHROPIC_API_KEY"
MANAGED_META_CREDENTIAL_NAME = "META_AI_API_KEY"
MANAGED_XAI_CREDENTIAL_NAME = "XAI_API_KEY"


@dataclass(frozen=True, slots=True)
class ManagedLlmCredential:
    """Credential slot selected for one managed LLM model."""

    name: str
    provider_label: str


_MANAGED_PROVIDER_CREDENTIALS: dict[str, ManagedLlmCredential] = {
    "openai": ManagedLlmCredential(MANAGED_OPENAI_CREDENTIAL_NAME, "OpenAI"),
    "anthropic": ManagedLlmCredential(MANAGED_ANTHROPIC_CREDENTIAL_NAME, "Anthropic"),
    "fireworks": ManagedLlmCredential(MANAGED_FIREWORKS_CREDENTIAL_NAME, "Fireworks"),
    "meta": ManagedLlmCredential(MANAGED_META_CREDENTIAL_NAME, "Meta"),
    "xai": ManagedLlmCredential(MANAGED_XAI_CREDENTIAL_NAME, "xAI"),
}


def managed_llm_credential_for_provider(
    provider: str | None,
) -> ManagedLlmCredential | None:
    """Return the managed credential slot for a built-in provider."""
    if provider is None:
        return None
    return _MANAGED_PROVIDER_CREDENTIALS.get(provider.strip().lower())
