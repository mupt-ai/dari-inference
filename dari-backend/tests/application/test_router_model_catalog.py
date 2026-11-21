import dataclasses
from pathlib import Path

import pytest

from agent_host.application.routing_model_catalog import (
    loader as routing_model_catalog_loader,
)
from agent_host.application.routing_model_catalog.execution import (
    execution_config_from_entry,
)
from agent_host.application.routing_model_catalog import (
    RouterModelCatalogEntry,
    initial_router_configuration,
    built_in_router_model_catalog_entries,
)


def test_every_catalog_model_declares_a_context_window() -> None:
    entries = built_in_router_model_catalog_entries()

    assert all(entry.context_window is not None for entry in entries)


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


def test_gateway_offerings_are_byok_on_the_gateway_endpoint() -> None:
    offerings = {
        (entry.id, entry.provider): entry
        for entry in routing_model_catalog_loader.built_in_router_model_offerings()
    }

    for gateway, label, base_url in (
        ("openrouter", "OpenRouter", "https://openrouter.ai/api/v1"),
        ("vercel-ai-gateway", "Vercel AI Gateway", "https://ai-gateway.vercel.sh/v1"),
    ):
        entry = offerings[("openai/gpt-6-astra", gateway)]
        config = execution_config_from_entry(entry)
        assert entry.provider_label == label
        assert not entry.supports_managed_key
        assert (config.api, config.base_url) == ("openai-completions", base_url)

    assert offerings[("deepseek-ai/DeepSeek-V4.1-Flash-1017", "vercel-ai-gateway")]


@pytest.mark.parametrize(
    ("model_id", "native_id", "cached_input"),
    [
        ("openai/gpt-6.1-sol", "openai/gpt-6.1-sol", 0.1),
        ("openai/gpt-6-sol", "openai/gpt-6-sol", 0.2),
        ("openai/gpt-6-luna", "openai/gpt-6-luna", 0.01),
        ("anthropic/claude-fable-5-1", "anthropic/claude-fable-5.1", 0.25),
    ],
)
def test_new_vercel_offerings_resolve_byok_execution(
    model_id: str,
    native_id: str,
    cached_input: float,
) -> None:
    entry = next(
        entry
        for entry in routing_model_catalog_loader.built_in_router_model_offerings()
        if entry.id == model_id and entry.provider == "vercel-ai-gateway"
    )
    config = execution_config_from_entry(entry)
    assert config.native_model_id == native_id
    assert config.base_url == "https://ai-gateway.vercel.sh/v1"
    assert config.api == "openai-completions"
    assert not entry.supports_managed_key
    assert entry.cost.cached_input == cached_input
    assert entry.max_output_tokens == 128000
    if model_id.startswith("openai/"):
        assert entry.standard_context_limit == 272000
        assert entry.cost.tiers[0].input_tokens_above == 272000
        assert entry.supported_thinking_levels == (
            "off",
            "low",
            "medium",
            "high",
            "xhigh",
            "max",
        )


@pytest.mark.parametrize(
    ("document", "mappings", "update", "message"),
    [
        (
            "gateway_model_mappings_document",
            "gateway_model_mappings",
            {"gateway": "acme"},
            "unknown gateway 'acme'",
        ),
        (
            "gateway_model_mappings_document",
            "gateway_model_mappings",
            {"model_id": "unknown/model"},
            "Gateway mapping references unknown router model",
        ),
        (
            "provider_model_mappings_document",
            "provider_model_mappings",
            {"provider": " OpenRouter"},
            "belong in the gateway model mappings",
        ),
    ],
)
def test_gateway_and_provider_mappings_stay_split(
    monkeypatch: pytest.MonkeyPatch,
    document: str,
    mappings: str,
    update: dict[str, str],
    message: str,
) -> None:
    original = getattr(routing_model_catalog_loader, document)()
    first, *rest = getattr(original, mappings)
    invalid_document = original.model_copy(
        update={mappings: (first.model_copy(update=update), *rest)}
    )
    monkeypatch.setattr(
        routing_model_catalog_loader, document, lambda: invalid_document
    )
    routing_model_catalog_loader.built_in_router_model_offerings.cache_clear()

    with pytest.raises(ValueError, match=message):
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
    assert config.enabled_models == (
        "openai/gpt-6.2-sol",
        "openai/gpt-6-luna",
    )
    assert config.model_thinking_levels == {
        "openai/gpt-6.2-sol": ("high", "low"),
        "openai/gpt-6-luna": ("high", "low"),
    }
    assert config.speculative_routing is True
    assert config.primary_retries == 3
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


def test_amazon_bedrock_offerings_are_byok_regional_converse_stream() -> None:
    offerings = routing_model_catalog_loader.built_in_router_model_offerings()
    bedrock = {
        entry.id: entry for entry in offerings if entry.provider == "amazon-bedrock"
    }

    assert bedrock
    for entry in bedrock.values():
        assert entry.api == "bedrock-converse-stream"
        assert entry.base_url == "https://bedrock-runtime.us-east-1.amazonaws.com"
        # Managed (Dari-owned) Bedrock credentials are not provisioned; these
        # mappings serve BYOK Bedrock API keys only.
        assert entry.supports_managed_key is False
        assert entry.native_model_id.startswith("us.")
        assert entry.cost is not None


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


def test_microsoft_azure_offerings_are_byok_with_credential_endpoints() -> None:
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

    assert azure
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


def test_meta_offerings_use_the_responses_api() -> None:
    from agent_host.application.routing_model_catalog.loader import (
        built_in_router_model_offerings,
    )

    # Meta denies Muse Code subscription keys on chat completions.
    meta = [
        entry for entry in built_in_router_model_offerings() if entry.provider == "meta"
    ]

    assert meta
    assert {entry.api for entry in meta} == {"openai-responses"}


def test_google_offerings_are_byok_on_the_gemini_api() -> None:
    from agent_host.application.routing_model_catalog.loader import (
        built_in_router_model_offerings,
    )

    google = [
        entry
        for entry in built_in_router_model_offerings()
        if entry.provider == "google"
    ]

    assert {entry.id for entry in google} == {
        "google/gemini-4-argon",
        "google/gemini-4-carbon",
        "google/gemini-4-neon",
        "google/gemini-4-hydrogen",
        "google/gemini-3.8-flash",
    }
    for entry in google:
        assert entry.provider_label == "Google"
        assert entry.api == "google-generative-ai"
        assert entry.base_url == "https://generativelanguage.googleapis.com/v1beta"
        assert entry.native_model_id == entry.id.partition("/")[2]
        assert entry.supports_managed_key is False


def test_default_preset_is_the_only_source_of_initial_router_models() -> None:
    presets = routing_model_catalog_loader.router_model_suggestions_document()
    assert {item.id for item in presets.suggestions} == {
        "codex",
        "claude",
        "default",
        "muse",
    }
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
def test_preset_config_requires_each_named_preset_once(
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
                    }
                    for name in ids
                ]
            }
        )
