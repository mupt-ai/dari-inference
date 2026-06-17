from agent_host.contracts.managed_llm import (
    MANAGED_ANTHROPIC_CREDENTIAL_NAME,
    MANAGED_OPENAI_CREDENTIAL_NAME,
    MANAGED_BASETEN_CREDENTIAL_NAME,
    is_managed_native_llm,
    is_managed_native_llm_model,
    managed_llm_credential_for,
    managed_llm_credential_for_model,
)


def test_openai_prefixed_models_use_managed_openai_credentials() -> None:
    assert (
        managed_llm_credential_for_model("openai/gpt-5.1").name
        == MANAGED_OPENAI_CREDENTIAL_NAME
    )


def test_anthropic_prefixed_models_use_managed_anthropic_credentials() -> None:
    assert (
        managed_llm_credential_for_model("anthropic/claude-sonnet-4.6").name
        == MANAGED_ANTHROPIC_CREDENTIAL_NAME
    )


def test_baseten_model_slugs_use_managed_baseten_credentials() -> None:
    assert (
        managed_llm_credential_for_model("deepseek-ai/DeepSeek-V4-Pro").name
        == MANAGED_BASETEN_CREDENTIAL_NAME
    )


def test_bare_models_use_managed_baseten_credentials() -> None:
    assert (
        managed_llm_credential_for_model("gpt-5.1").name
        == MANAGED_BASETEN_CREDENTIAL_NAME
    )
    assert (
        managed_llm_credential_for_model("claude-sonnet-4-6").name
        == MANAGED_BASETEN_CREDENTIAL_NAME
    )


def test_explicit_baseten_provider_uses_managed_baseten_even_for_openai_model() -> None:
    assert (
        managed_llm_credential_for("baseten", "openai/gpt-5.1").name
        == MANAGED_BASETEN_CREDENTIAL_NAME
    )


def test_explicit_native_providers_select_native_managed_credentials() -> None:
    assert (
        managed_llm_credential_for("openai", "gpt-5.1").name
        == MANAGED_OPENAI_CREDENTIAL_NAME
    )
    assert (
        managed_llm_credential_for("anthropic", "claude-sonnet-4-6").name
        == MANAGED_ANTHROPIC_CREDENTIAL_NAME
    )


def test_managed_native_llm_model_only_detects_openai_and_anthropic_prefixes() -> None:
    assert is_managed_native_llm_model("openai/gpt-5.1") is True
    assert is_managed_native_llm_model("anthropic/claude-sonnet-4-6") is True
    assert is_managed_native_llm_model("gpt-5.1") is False
    assert is_managed_native_llm_model("claude-sonnet-4-6") is False
    assert is_managed_native_llm_model("deepseek-ai/DeepSeek-V4-Pro") is False
    assert is_managed_native_llm("baseten", "openai/gpt-5.1") is False
    assert is_managed_native_llm("openai", "gpt-5.1") is True
