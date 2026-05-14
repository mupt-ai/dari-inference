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


def managed_llm_credential_for(
    provider: str | None, model: str
) -> ManagedLlmCredential:
    """Return the managed credential slot for one provider/model pair."""
    normalized_provider = None if provider is None else provider.strip().lower()
    normalized_model = model.strip().lower()
    if normalized_provider == "openai" or (
        normalized_provider is None and normalized_model.startswith("openai/")
    ):
        return ManagedLlmCredential(MANAGED_OPENAI_CREDENTIAL_NAME, "OpenAI")
    if normalized_provider == "anthropic" or (
        normalized_provider is None and normalized_model.startswith("anthropic/")
    ):
        return ManagedLlmCredential(MANAGED_ANTHROPIC_CREDENTIAL_NAME, "Anthropic")
    return ManagedLlmCredential(MANAGED_OPENROUTER_CREDENTIAL_NAME, "OpenRouter")


def managed_llm_credential_for_model(model: str) -> ManagedLlmCredential:
    """Return the managed credential slot for one manifest model id."""
    return managed_llm_credential_for(None, model)


def is_managed_native_llm(provider: str | None, model: str) -> bool:
    """Return whether one model uses direct managed OpenAI/Anthropic."""
    normalized_provider = None if provider is None else provider.strip().lower()
    normalized_model = model.strip().lower()
    return normalized_provider in {"openai", "anthropic"} or (
        normalized_provider is None
        and normalized_model.startswith(("openai/", "anthropic/"))
    )


def is_managed_native_llm_model(model: str) -> bool:
    """Return whether one manifest model id uses direct managed OpenAI/Anthropic."""
    return is_managed_native_llm(None, model)
