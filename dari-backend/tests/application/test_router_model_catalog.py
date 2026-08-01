import dataclasses

import pytest

import agent_host.application.routing_model_catalog as routing_model_catalog_module
from agent_host.application.routing_model_catalog import (
    RouterModelCatalogEntry,
    initial_router_configuration,
    built_in_router_model_catalog_entries,
)


def test_default_router_model_catalog_has_context_windows() -> None:
    entries = built_in_router_model_catalog_entries()

    assert all(entry.context_window is not None for entry in entries)
    assert {
        "openai/gpt-5.5": 1_050_000,
        "openai/gpt-4.1-mini": 1_047_576,
        "anthropic/claude-opus-4-8": 1_000_000,
        "anthropic/claude-sonnet-5": 1_000_000,
        "anthropic/claude-opus-5": 1_000_000,
        "anthropic/claude-sonnet-4-6": 1_000_000,
        "anthropic/claude-haiku-4-5": 200_000,
        "fireworks/deepseek-ai/DeepSeek-V4-Pro": 1_000_000,
        "fireworks/deepseek-ai/DeepSeek-V4-Flash": 1_000_000,
        "fireworks/deepseek-ai/DeepSeek-V4-Flash-0731": 1_000_000,
        "fireworks/zai-org/GLM-5.2": 1_048_575,
        "fireworks/moonshotai/Kimi-K3": 1_048_576,
    }.items() <= {entry.id: entry.context_window for entry in entries}.items()

    kimi_k3 = next(
        entry for entry in entries if entry.id == "fireworks/moonshotai/Kimi-K3"
    )
    assert kimi_k3.native_model_id == "accounts/fireworks/models/kimi-k3"
    assert kimi_k3.max_output_tokens == 131_072
    assert kimi_k3.supported_thinking_levels == ("low", "high", "max")
    assert kimi_k3.default_thinking_level == "max"
    assert kimi_k3.thinking_level_aliases == {
        "off": "low",
        "minimal": "low",
        "medium": "high",
        "xhigh": "max",
    }
    assert kimi_k3.average_output_tokens == {
        "low": 117,
        "high": 186,
        "max": 248,
    }
    assert kimi_k3.cost is not None
    assert kimi_k3.cost.input == 3.0
    assert kimi_k3.cost.output == 15.0
    assert kimi_k3.cost.cached_input == 0.3
    assert kimi_k3.cost.cache_write == 0.0


def test_initial_router_configuration_uses_the_slm_policy_candidate_family() -> None:
    config = initial_router_configuration()

    assert config.alias == "default"
    assert config.eval_ids == (
        "evl_public_aa_terminalbench_hard",
        "evl_public_vals_terminal_bench_2_1",
        "evl_public_aa_itbench",
        "evl_public_aa_tau2_telecom",
        "evl_public_aa_scicode",
        "evl_public_vals_live_code_bench",
        "evl_public_vals_swe_bench_verified",
        "evl_public_vals_vibe_code_bench",
        "evl_public_aa_intelligence_index",
        "evl_public_aa_long_context_reasoning",
    )
    assert config.enabled_models == (
        "fireworks/moonshotai/Kimi-K3",
        "openai/gpt-5.6-sol",
        "fireworks/zai-org/GLM-5.2",
        "fireworks/deepseek-ai/DeepSeek-V4-Flash-0731",
    )
    assert config.model_thinking_levels == {
        # Kimi K3 exposes low/high/max natively; its catalog alias maps the
        # user-facing medium effort to high.
        "fireworks/moonshotai/Kimi-K3": ("high", "max"),
        "openai/gpt-5.6-sol": ("medium", "high", "xhigh"),
        "fireworks/zai-org/GLM-5.2": ("high",),
        "fireworks/deepseek-ai/DeepSeek-V4-Flash-0731": ("off", "high", "max"),
    }
    assert config.speculative_routing is True
    assert config.model_fallback_enabled is False
    assert config.personal_oauth_enabled is True
    assert config.personal_oauth_fallback_enabled is True


def test_initial_router_configuration_rejects_invalid_policy_catalogs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    document = routing_model_catalog_module._catalog_document()
    entries = built_in_router_model_catalog_entries()
    base = document.initial_router

    def assert_invalid(
        update: dict[str, object],
        message: str,
        *,
        catalog_entries: tuple[RouterModelCatalogEntry, ...] = entries,
    ) -> None:
        invalid_document = document.model_copy(
            update={"initial_router": base.model_copy(update=update)}
        )
        monkeypatch.setattr(
            routing_model_catalog_module,
            "_catalog_document",
            lambda: invalid_document,
        )
        monkeypatch.setattr(
            routing_model_catalog_module,
            "built_in_router_model_catalog_entries",
            lambda: catalog_entries,
        )
        initial_router_configuration.cache_clear()
        with pytest.raises(RuntimeError, match=message):
            initial_router_configuration()

    first_model = base.enabled_models[0]
    assert_invalid({"alias": "alternate"}, "stable API contract")
    assert_invalid({"name": ""}, "name must not be empty")
    assert_invalid({"eval_ids": ()}, "import at least one eval")
    assert_invalid(
        {"eval_ids": tuple(f"evl_{index}" for index in range(11))},
        "cannot import more than 10 evals",
    )
    assert_invalid(
        {"eval_ids": (base.eval_ids[0], base.eval_ids[0])},
        "eval IDs must be unique",
    )
    assert_invalid(
        {"enabled_models": (), "model_thinking_levels": {}},
        "enable at least one model",
    )
    assert_invalid(
        {
            "enabled_models": (first_model, first_model),
            "model_thinking_levels": {first_model: ["off"]},
        },
        "model IDs must be unique",
    )
    assert_invalid(
        {"model_thinking_levels": {first_model: ["off"]}},
        "must cover exactly",
    )
    assert_invalid(
        {
            "enabled_models": ("fireworks/unknown",),
            "model_thinking_levels": {"fireworks/unknown": ["off"]},
        },
        "is not in the catalog",
    )
    assert_invalid(
        {},
        "does not support managed credentials",
        catalog_entries=tuple(
            dataclasses.replace(entry, supports_managed_key=False)
            if entry.id == first_model
            else entry
            for entry in entries
        ),
    )
    assert_invalid(
        {
            "model_thinking_levels": {
                **base.model_thinking_levels,
                first_model: ["unsupported"],
            }
        },
        "thinking levels .* are invalid",
    )
    assert_invalid({"primary_retries": -1}, "must be non-negative")
    initial_router_configuration.cache_clear()
