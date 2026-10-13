"""Unit tests for `ManagedKeyConfig`."""

from __future__ import annotations

from agent_host.execution import ManagedKeyConfig


def test_managed_keys_fill_only_their_well_known_slots() -> None:
    config = ManagedKeyConfig(
        fireworks_api_key="managed-fireworks",
        openai_api_key="managed-openai",
        anthropic_api_key="managed-anthropic",
        meta_ai_api_key="managed-meta",
        xai_api_key="managed-xai",
    )

    assert config.managed_key_for("FIREWORKS_API_KEY") == "managed-fireworks"
    assert config.managed_key_for("OPENAI_API_KEY") == "managed-openai"
    assert config.managed_key_for("ANTHROPIC_API_KEY") == "managed-anthropic"
    assert config.managed_key_for("META_AI_API_KEY") == "managed-meta"
    assert config.managed_key_for("XAI_API_KEY") == "managed-xai"
    assert config.managed_key_for("CUSTOM_USER_SECRET") is None


def test_empty_managed_keys_are_treated_as_not_configured() -> None:
    config = ManagedKeyConfig(
        fireworks_api_key="  ",
        openai_api_key="",
        anthropic_api_key="  ",
        meta_ai_api_key="",
        xai_api_key=" ",
    )

    assert config.managed_key_for("FIREWORKS_API_KEY") is None
    assert config.managed_key_for("OPENAI_API_KEY") is None
    assert config.managed_key_for("ANTHROPIC_API_KEY") is None
    assert config.managed_key_for("META_AI_API_KEY") is None
    assert config.managed_key_for("XAI_API_KEY") is None
