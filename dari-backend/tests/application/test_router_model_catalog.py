import dataclasses
from pathlib import Path

import pytest

from agent_host.application.routing_model_catalog import (
    loader as routing_model_catalog_loader,
)
from agent_host.application.routing_model_catalog import (
    RouterModelCatalogEntry,
    initial_router_configuration,
    built_in_router_model_catalog_entries,
)


def test_default_router_model_catalog_has_context_windows() -> None:
    entries = built_in_router_model_catalog_entries()

    assert all(entry.context_window is not None for entry in entries)
    assert {
        "openai/gpt-6-astra": 1_050_000,
        "openai/gpt-6-sol": 1_050_000,
        "openai/gpt-6-luna": 1_050_000,
        "openai/gpt-5.6-sol": 1_050_000,
        "openai/gpt-5.6-terra": 1_050_000,
        "openai/gpt-5.6-luna": 1_050_000,
        "anthropic/claude-sonnet-5": 1_000_000,
        "anthropic/claude-fable-5-1": 1_000_000,
        "anthropic/claude-opus-5": 1_000_000,
        "anthropic/claude-haiku-4-5": 200_000,
        "deepseek-ai/DeepSeek-V4-Pro-0813": 1_048_576,
        "deepseek-ai/DeepSeek-V4-Flash-0731": 1_000_000,
        "zai-org/GLM-5.2": 1_048_575,
        "zai-org/GLM-5.3": 1_048_576,
        "zai-org/GLM-5.3-Flash": 1_048_576,
        "moonshotai/Kimi-K3": 1_048_576,
        "xai/grok-4.6": 500_000,
        "xai/grok-4.7": 500_000,
    }.items() <= {entry.id: entry.context_window for entry in entries}.items()

    astra = next(entry for entry in entries if entry.id == "openai/gpt-6-astra")
    assert astra.provider == "openai"
    assert astra.native_model_id == "gpt-6-astra"
    assert astra.context_window == 1_050_000
    assert astra.max_output_tokens == 128_000
    assert astra.supported_thinking_levels == (
        "low",
        "medium",
        "high",
        "xhigh",
        "max",
    )
    assert astra.default_thinking_level == "medium"
    assert astra.supports_managed_key is True
    assert astra.supports_fast_mode is True
    assert astra.cost is not None
    assert astra.cost.input == 10.0
    assert astra.cost.output == 50.0
    assert astra.cost.cached_input == 1.0
    assert astra.cost.cache_write == 12.5
    assert astra.fast_mode_cost is not None
    assert astra.fast_mode_cost.input == 20.0
    assert astra.fast_mode_cost.output == 100.0

    entries_by_id = {entry.id: entry for entry in entries}
    gpt6_sol = entries_by_id["openai/gpt-6-sol"]
    gpt6_luna = entries_by_id["openai/gpt-6-luna"]
    for model, native_id in ((gpt6_sol, "gpt-6-sol"), (gpt6_luna, "gpt-6-luna")):
        assert model.provider == "openai"
        assert model.native_model_id == native_id
        assert model.context_window == 1_050_000
        assert model.standard_context_limit == 272_000
        assert model.max_output_tokens == 128_000
        assert model.supported_thinking_levels == (
            "off",
            "low",
            "medium",
            "high",
            "xhigh",
            "max",
        )
        assert model.default_thinking_level == "medium"
        assert model.supports_managed_key is True
        assert model.supports_fast_mode is True
    # OpenAI model and pricing pages: https://platform.openai.com/docs/pricing
    # https://platform.openai.com/docs/models/gpt-6-sol
    # https://platform.openai.com/docs/models/gpt-6-luna
    # USD per million tokens: input, output, cached input, cache write.
    for model, standard, long_context, fast, fast_long_context in (
        (
            gpt6_sol,
            (2, 10, 0.2, 2.5),
            (4, 15, 0.4, 5),
            (4, 20, 0.4, 5),
            (8, 30, 0.8, 10),
        ),
        (
            gpt6_luna,
            (0.1, 0.5, 0.01, 0.125),
            (0.2, 0.75, 0.02, 0.25),
            (0.2, 1, 0.02, 0.25),
            (0.4, 1.5, 0.04, 0.5),
        ),
    ):
        assert model.cost is not None
        assert model.fast_mode_cost is not None
        for cost, expected, tier_expected in (
            (model.cost, standard, long_context),
            (model.fast_mode_cost, fast, fast_long_context),
        ):
            assert (cost.input, cost.output, cost.cached_input, cost.cache_write) == expected
            assert len(cost.tiers) == 1
            tier = cost.tiers[0]
            assert tier.input_tokens_above == 272_000
            assert (tier.input, tier.output, tier.cached_input, tier.cache_write) == tier_expected

    fable = next(entry for entry in entries if entry.id == "anthropic/claude-fable-5-1")
    assert fable.provider == "anthropic"
    assert fable.native_model_id == "claude-fable-5-1"
    assert fable.context_window == 1_000_000
    assert fable.max_output_tokens == 128_000
    assert fable.supported_thinking_levels == (
        "low",
        "medium",
        "high",
        "xhigh",
        "max",
    )
    assert fable.default_thinking_level == "high"
    assert fable.average_output_tokens == {
        "low": 465,
        "medium": 465,
        "high": 465,
        "xhigh": 465,
        "max": 465,
    }
    assert fable.supports_managed_key is True
    assert fable.cost is not None
    assert fable.cost.input == 10.0
    assert fable.cost.output == 50.0
    assert fable.cost.cached_input == 0.25
    assert fable.cost.cache_write == 12.5

    legacy_fable = next(
        entry for entry in entries if entry.id == "anthropic/claude-fable-5"
    )
    assert legacy_fable.deprecated is True
    legacy_opus = next(
        entry for entry in entries if entry.id == "anthropic/claude-opus-5"
    )
    assert legacy_opus.deprecated is True
    legacy_gpt56_sol = next(
        entry for entry in entries if entry.id == "openai/gpt-5.6-sol"
    )
    assert legacy_gpt56_sol.deprecated is True
    legacy_gpt56_luna = next(
        entry for entry in entries if entry.id == "openai/gpt-5.6-luna"
    )
    assert legacy_gpt56_luna.deprecated is True
    legacy_haiku = next(
        entry for entry in entries if entry.id == "anthropic/claude-haiku-4-5"
    )
    assert legacy_haiku.deprecated is True
    legacy_glm = next(entry for entry in entries if entry.id == "zai-org/GLM-5.2")
    assert legacy_glm.deprecated is True
    legacy_deepseek_pro = next(
        entry for entry in entries if entry.id == "deepseek-ai/DeepSeek-V4-Pro-0813"
    )
    assert legacy_deepseek_pro.deprecated is True
    legacy_deepseek_flash = next(
        entry
        for entry in entries
        if entry.id == "deepseek-ai/DeepSeek-V4-Flash-0731"
    )
    assert legacy_deepseek_flash.deprecated is True
    legacy_grok = next(entry for entry in entries if entry.id == "xai/grok-4.6")
    assert legacy_grok.deprecated is True
    current_grok = next(entry for entry in entries if entry.id == "xai/grok-4.7")
    assert current_grok.deprecated is False
    current_deepseek_flash = next(
        entry for entry in entries if entry.id == "deepseek-ai/DeepSeek-V4.1-Flash"
    )
    assert current_deepseek_flash.deprecated is False

    kimi_k3 = next(entry for entry in entries if entry.id == "moonshotai/Kimi-K3")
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

    glm = next(entry for entry in entries if entry.id == "zai-org/GLM-5.3")
    assert glm.provider == "fireworks"
    assert glm.native_model_id == "accounts/fireworks/models/glm-5p3"
    assert glm.max_output_tokens == 131_072
    assert glm.supported_thinking_levels == ("low", "high", "max")
    assert glm.default_thinking_level == "high"
    assert glm.thinking_level_aliases == {
        "off": "low",
        "minimal": "low",
        "medium": "high",
        "xhigh": "max",
    }
    assert glm.average_output_tokens == {
        "low": 59,
        "high": 419,
        "max": 441,
    }
    assert glm.supports_managed_key is True
    assert glm.cost is not None
    assert glm.cost.input == 1.4
    assert glm.cost.output == 4.4
    assert glm.cost.cached_input == 0.26
    assert glm.cost.cache_write == 0.0

    glm_flash = next(entry for entry in entries if entry.id == "zai-org/GLM-5.3-Flash")
    assert glm_flash.provider == "fireworks"
    assert glm_flash.native_model_id == "accounts/fireworks/models/glm-5p3-flash"
    assert glm_flash.max_output_tokens is None
    assert glm_flash.supported_thinking_levels == ("low", "high", "max")
    assert glm_flash.default_thinking_level == "high"
    assert glm_flash.thinking_level_aliases == {
        "off": "low",
        "minimal": "low",
        "medium": "high",
        "xhigh": "max",
    }
    assert glm_flash.average_output_tokens == {
        "low": 64,
        "high": 85,
        "max": 270,
    }
    assert glm_flash.supports_managed_key is True
    assert glm_flash.cost is not None
    assert glm_flash.cost.input == 0.5
    assert glm_flash.cost.output == 1.5
    assert glm_flash.cost.cached_input == 0.05
    assert glm_flash.cost.cache_write == 0.0


def test_provider_mappings_reject_unknown_catalog_models(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    document = routing_model_catalog_loader.provider_model_mappings_document()
    first = document.provider_model_mappings[0]
    invalid_document = document.model_copy(
        update={
            "provider_model_mappings": (
                first.model_copy(update={"model_id": "unknown/model"}),
                *document.provider_model_mappings[1:],
            )
        }
    )
    monkeypatch.setattr(
        routing_model_catalog_loader,
        "provider_model_mappings_document",
        lambda: invalid_document,
    )
    routing_model_catalog_loader.built_in_router_model_offerings.cache_clear()

    with pytest.raises(ValueError, match="references unknown router model"):
        routing_model_catalog_loader.built_in_router_model_offerings()

    routing_model_catalog_loader.built_in_router_model_offerings.cache_clear()


def test_initial_router_config_wraps_invalid_json(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    invalid_path = tmp_path / "initial-router.json"
    invalid_path.write_text("not json", encoding="utf-8")
    monkeypatch.setattr(
        routing_model_catalog_loader,
        "INITIAL_ROUTER_PATH",
        invalid_path,
    )
    routing_model_catalog_loader.initial_router_config.cache_clear()

    with pytest.raises(RuntimeError, match="Invalid initial router configuration"):
        routing_model_catalog_loader.initial_router_config()

    routing_model_catalog_loader.initial_router_config.cache_clear()


def test_initial_router_configuration_uses_the_slm_policy_candidate_family() -> None:
    config = initial_router_configuration()

    assert config.alias == "default"
    assert config.eval_ids == (
        "evl_public_vals_code_migration",
        "evl_public_aa_terminalbench_4_0",
        "evl_public_vals_index",
        "evl_public_vals_vibe_code_bench",
        "evl_public_aa_automationbench",
        "evl_public_aa_gdpval",
        "evl_public_aa_scicode",
        "evl_public_aa_briefcase",
        "evl_public_aa_intelligence_index",
        "evl_public_vals_excel_modeling",
    )
    assert config.enabled_models == (
        "openai/gpt-6-astra",
        "openai/gpt-6-luna",
        "openai/gpt-6-sol",
    )
    assert config.model_thinking_levels == {
        "openai/gpt-6-astra": ("medium",),
        "openai/gpt-6-luna": ("high",),
        "openai/gpt-6-sol": ("high",),
    }
    assert config.speculative_routing is True
    assert config.primary_retries == 3
    assert config.model_fallback_enabled is True
    assert config.personal_oauth_enabled is False
    assert config.personal_oauth_fallback_enabled is False
    assert config.eval_score_imputation is True


def test_initial_router_configuration_rejects_invalid_policy_catalogs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entries = built_in_router_model_catalog_entries()
    base = routing_model_catalog_loader.initial_router_config()

    def assert_invalid(
        update: dict[str, object],
        message: str,
        *,
        catalog_entries: tuple[RouterModelCatalogEntry, ...] = entries,
    ) -> None:
        invalid_config = base.model_copy(update=update)
        monkeypatch.setattr(
            routing_model_catalog_loader,
            "initial_router_config",
            lambda: invalid_config,
        )
        monkeypatch.setattr(
            routing_model_catalog_loader,
            "built_in_router_model_offerings",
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


def test_amazon_bedrock_is_a_builtin_provider_with_converse_stream_defaults() -> None:
    from agent_host.application.routing_model_catalog.providers import (
        default_api,
        default_base_url,
        is_builtin_provider,
        provider_label,
    )

    assert is_builtin_provider("amazon-bedrock")
    assert provider_label("amazon-bedrock") == "Amazon Bedrock"
    assert default_api("amazon-bedrock") == "bedrock-converse-stream"
    assert (
        default_base_url("amazon-bedrock")
        == "https://bedrock-runtime.us-east-1.amazonaws.com"
    )


def test_amazon_bedrock_offerings_cover_openai_and_claude_models_byok_only() -> None:
    offerings = routing_model_catalog_loader.built_in_router_model_offerings()
    bedrock = {
        entry.id: entry for entry in offerings if entry.provider == "amazon-bedrock"
    }

    assert set(bedrock) == {
        "openai/gpt-5.6-sol",
        "openai/gpt-5.6-terra",
        "openai/gpt-5.6-luna",
        "anthropic/claude-opus-5-5",
        "anthropic/claude-opus-5",
        "anthropic/claude-sonnet-5",
        "anthropic/claude-fable-5-1",
        "anthropic/claude-fable-5",
        "anthropic/claude-haiku-4-5",
    }
    for entry in bedrock.values():
        assert entry.api == "bedrock-converse-stream"
        assert entry.base_url == "https://bedrock-runtime.us-east-1.amazonaws.com"
        # Managed (Dari-owned) Bedrock credentials are not provisioned; these
        # mappings serve BYOK Bedrock API keys only.
        assert entry.supports_managed_key is False
        assert entry.native_model_id.startswith("us.")
        assert entry.cost is not None

    sol = bedrock["openai/gpt-5.6-sol"]
    assert sol.native_model_id == "us.openai.gpt-5.6-sol"
    assert sol.context_window == 1_050_000
    assert sol.max_output_tokens == 128_000

    sonnet = bedrock["anthropic/claude-sonnet-5"]
    assert sonnet.native_model_id == "us.anthropic.claude-sonnet-5"
    assert sonnet.context_window == 1_000_000
    assert sonnet.max_output_tokens == 128_000

    fable = bedrock["anthropic/claude-fable-5-1"]
    assert fable.native_model_id == "us.anthropic.claude-fable-5-1"
    assert fable.context_window == 1_000_000
    assert fable.max_output_tokens == 128_000


def test_microsoft_azure_is_a_builtin_provider_whose_endpoint_comes_from_the_credential() -> (
    None
):
    from agent_host.application.routing_model_catalog.providers import (
        default_api,
        default_base_url,
        endpoint_from_credential,
        is_builtin_provider,
        provider_label,
    )

    assert is_builtin_provider("azure")
    assert provider_label("azure") == "Microsoft Azure"
    assert default_api("azure") == "azure-openai-responses"
    assert default_base_url("azure") is None
    assert endpoint_from_credential("azure")
    assert not endpoint_from_credential("amazon-bedrock")


def test_microsoft_azure_offerings_cover_openai_and_claude_models_byok_only() -> None:
    from agent_host.application.routing_model_catalog.execution import (
        execution_config_from_entry,
    )
    from agent_host.application.routing_model_catalog.loader import (
        built_in_router_model_offerings,
    )

    azure = {
        entry.id: entry
        for entry in built_in_router_model_offerings()
        if entry.provider == "azure"
    }

    assert set(azure) == {
        "openai/gpt-6-astra",
        "openai/gpt-5.6-sol",
        "openai/gpt-5.6-terra",
        "openai/gpt-5.6-luna",
        "anthropic/claude-opus-5-5",
        "anthropic/claude-opus-5",
        "anthropic/claude-sonnet-5",
        "anthropic/claude-fable-5-1",
        "deepseek-ai/DeepSeek-V4-Flash-0731",
        "xai/grok-4.6",
        "xai/grok-4.7",
    }
    expected_api = {
        "openai": "azure-openai-responses",
        "anthropic": "anthropic-messages",
        # Foundry serves partner models through its OpenAI-compatible
        # chat completions endpoint.
        "deepseek-ai": "openai-completions",
        "xai": "openai-completions",
    }
    for entry in azure.values():
        owner, _, model_name = entry.id.partition("/")
        assert entry.provider_label == "Microsoft Azure"
        # The saved credential supplies the resource endpoint per router.
        assert entry.base_url is None
        assert entry.supports_managed_key is False
        # Azure deployments default to the model name.
        assert entry.native_model_id == model_name
        assert entry.api == expected_api[owner]
        assert entry.context_window is not None
        assert entry.cost is not None

    config = execution_config_from_entry(azure["openai/gpt-5.6-sol"])
    assert config.base_url is None
    assert config.api == "azure-openai-responses"


def test_default_preset_is_the_only_source_of_initial_router_models() -> None:
    presets = routing_model_catalog_loader.router_model_suggestions_document()
    assert {item.id for item in presets.suggestions} == {"codex", "claude", "default"}
    default = next(item for item in presets.suggestions if item.id == "default")
    config = initial_router_configuration()
    assert config.enabled_models == tuple(default.models)
    assert dict(config.model_thinking_levels) == default.models
    catalog = routing_model_catalog_loader.catalog_document()
    providers = {model.id: model.default_provider for model in catalog.models}
    assert dict(config.model_providers) == {
        model_id: providers[model_id] for model_id in default.models
    }


@pytest.mark.parametrize(
    "ids",
    [
        ("codex", "claude"),
        ("codex", "claude", "claude"),
        ("general", "codex", "claude"),
    ],
)
def test_preset_config_requires_exactly_three_named_presets(
    ids: tuple[str, ...],
) -> None:
    from agent_host.application.routing_model_catalog.schemas import (
        RouterModelSuggestionsFile,
    )

    with pytest.raises(ValueError):
        RouterModelSuggestionsFile.model_validate(
            {
                "suggestions": [
                    {
                        "id": name,
                        "label": name,
                        "description": "test",
                        "models": {"test/model": ["high"]},
                        "eval_ids": [],
                    }
                    for name in ids
                ]
            }
        )
