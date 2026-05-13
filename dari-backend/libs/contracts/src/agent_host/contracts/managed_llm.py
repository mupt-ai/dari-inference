"""Managed LLM routing helpers shared across publish and runtime paths."""

from __future__ import annotations

from dataclasses import dataclass


MANAGED_OPENROUTER_CREDENTIAL_NAME = "OPENROUTER_API_KEY"
MANAGED_OPENAI_CREDENTIAL_NAME = "OPENAI_API_KEY"
MANAGED_ANTHROPIC_CREDENTIAL_NAME = "ANTHROPIC_API_KEY"


@dataclass(frozen=True, slots=True)
class ManagedLlmCredential:
    """Credential slot selected for one managed LLM model."""

    name: str
    provider_label: str


def managed_llm_credential_for_model(model: str) -> ManagedLlmCredential:
    """Return the managed credential slot for one manifest model id."""
    normalized = model.strip().lower()
    if normalized.startswith("openai/"):
        return ManagedLlmCredential(MANAGED_OPENAI_CREDENTIAL_NAME, "OpenAI")
    if normalized.startswith("anthropic/"):
        return ManagedLlmCredential(MANAGED_ANTHROPIC_CREDENTIAL_NAME, "Anthropic")
    return ManagedLlmCredential(MANAGED_OPENROUTER_CREDENTIAL_NAME, "OpenRouter")


def is_managed_native_llm_model(model: str) -> bool:
    """Return whether one manifest model id uses direct managed OpenAI/Anthropic."""
    normalized = model.strip().lower()
    return normalized.startswith(("openai/", "anthropic/"))
