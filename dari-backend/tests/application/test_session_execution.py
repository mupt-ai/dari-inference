from agent_host.application.session_execution import _extract_llm_config_json
from agent_host.contracts import DEFAULT_LLM_BASE_URL


def test_extract_llm_config_keeps_prefixed_openai_model_native() -> None:
    config = _extract_llm_config_json({"llm": {"model": "openai/gpt-5.1"}})

    assert config is not None
    assert "base_url" not in config


def test_extract_llm_config_keeps_prefixed_anthropic_model_native() -> None:
    config = _extract_llm_config_json({"llm": {"model": "anthropic/claude-sonnet-4.6"}})

    assert config is not None
    assert "base_url" not in config


def test_extract_llm_config_adds_openrouter_base_url_for_bare_models() -> None:
    config = _extract_llm_config_json({"llm": {"model": "gpt-5.1"}})

    assert config is not None
    assert config["base_url"] == DEFAULT_LLM_BASE_URL


def test_extract_llm_config_adds_openrouter_base_url_for_other_providers() -> None:
    config = _extract_llm_config_json({"llm": {"model": "x-ai/grok-code-fast-1"}})

    assert config is not None
    assert config["base_url"] == DEFAULT_LLM_BASE_URL
