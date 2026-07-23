"""Managed LLM routing helpers shared across publish and runtime paths."""

from __future__ import annotations

from dataclasses import dataclass


MANAGED_FIREWORKS_CREDENTIAL_NAME = "FIREWORKS_API_KEY"
MANAGED_OPENAI_CREDENTIAL_NAME = "OPENAI_API_KEY"
MANAGED_ANTHROPIC_CREDENTIAL_NAME = "ANTHROPIC_API_KEY"
MANAGED_META_CREDENTIAL_NAME = "META_AI_API_KEY"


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
}


def managed_llm_credential_for_provider(
    provider: str | None,
) -> ManagedLlmCredential | None:
    """Return the managed credential slot for a built-in provider."""
    if provider is None:
        return None
    return _MANAGED_PROVIDER_CREDENTIALS.get(provider.strip().lower())


def managed_llm_credential_for(
    provider: str | None, model: str
) -> ManagedLlmCredential:
    """Return the managed credential slot for one provider/model pair."""
    normalized_provider = None if provider is None else provider.strip().lower()
    normalized_model = model.strip().lower()
    if normalized_provider is not None:
        credential = managed_llm_credential_for_provider(normalized_provider)
        if credential is not None:
            return credential
        return ManagedLlmCredential(
            f"{normalized_provider.upper().replace('-', '_').replace('.', '_')}_API_KEY",
            _provider_label(normalized_provider),
        )
    for provider_name, credential in _MANAGED_PROVIDER_CREDENTIALS.items():
        if normalized_model.startswith(f"{provider_name}/"):
            return credential
    return _MANAGED_PROVIDER_CREDENTIALS["fireworks"]


def managed_llm_credential_for_model(model: str) -> ManagedLlmCredential:
    """Return the managed credential slot for one manifest model id."""
    return managed_llm_credential_for(None, model)


def is_managed_native_llm(provider: str | None, model: str) -> bool:
    """Return whether one model uses direct managed native OpenAI/Anthropic."""
    normalized_provider = None if provider is None else provider.strip().lower()
    normalized_model = model.strip().lower()
    return normalized_provider in {"openai", "anthropic"} or (
        normalized_provider is None
        and normalized_model.startswith(("openai/", "anthropic/"))
    )


def is_managed_native_llm_model(model: str) -> bool:
    """Return whether one manifest model id uses direct managed OpenAI/Anthropic."""
    return is_managed_native_llm(None, model)


def _provider_label(provider: str) -> str:
    return (
        " ".join(
            part.capitalize() for part in provider.replace("_", "-").split("-") if part
        )
        or provider
    )
