"""Managed LLM credential slot selection."""

from agent_host.contracts.managed_llm import (
    ManagedLlmCredential,
    managed_llm_credential_for_provider,
)


def test_known_providers_map_to_their_credential_slots() -> None:
    assert managed_llm_credential_for_provider("openai") == ManagedLlmCredential(
        "OPENAI_API_KEY", "OpenAI"
    )
    assert managed_llm_credential_for_provider("anthropic") == ManagedLlmCredential(
        "ANTHROPIC_API_KEY", "Anthropic"
    )
    assert managed_llm_credential_for_provider("fireworks") == ManagedLlmCredential(
        "FIREWORKS_API_KEY", "Fireworks"
    )
    assert managed_llm_credential_for_provider("meta") == ManagedLlmCredential(
        "META_AI_API_KEY", "Meta"
    )
    assert managed_llm_credential_for_provider("xai") == ManagedLlmCredential(
        "XAI_API_KEY", "xAI"
    )


def test_provider_lookup_normalizes_case_and_whitespace() -> None:
    credential = managed_llm_credential_for_provider("  Fireworks ")
    assert credential is not None
    assert credential.name == "FIREWORKS_API_KEY"


def test_providers_without_managed_keys_resolve_to_none() -> None:
    # BYOK-only and unknown providers must surface "no managed credential"
    # explicitly instead of borrowing another provider's key slot.
    assert managed_llm_credential_for_provider("openrouter") is None
    assert managed_llm_credential_for_provider("amazon-bedrock") is None
    assert managed_llm_credential_for_provider("acme") is None
    assert managed_llm_credential_for_provider(None) is None
