from __future__ import annotations

from agent_host.application.official_evals import load_official_eval_catalog
from agent_host.application.routing_model_catalog import (
    built_in_router_model_catalog_entries,
)


def test_official_eval_catalog_covers_every_router_model() -> None:
    catalog = load_official_eval_catalog()
    router_models = built_in_router_model_catalog_entries()

    assert {item.model_id for item in catalog.coverage} == {
        item.id for item in router_models
    }


def test_official_eval_catalog_preserves_reported_inference_settings() -> None:
    catalog = load_official_eval_catalog()
    kimi = [
        item for item in catalog.observations if item.model_id == "moonshotai/Kimi-K3"
    ]
    unspecified = [
        item
        for item in catalog.observations
        if item.model_id == "anthropic/claude-opus-5"
    ]

    assert kimi
    assert all(item.thinking_level == "max" for item in kimi)
    assert all(item.published_inference_setting == "max" for item in kimi)
    assert unspecified
    assert all(item.thinking_level is None for item in unspecified)
    assert all(
        item.published_inference_setting == "not reported" for item in unspecified
    )


def test_openai_preview_chart_rows_preserve_reasoning_and_variants() -> None:
    catalog = load_official_eval_catalog()
    openai = [
        item for item in catalog.observations if item.model_id.startswith("openai/")
    ]

    assert len(openai) == 65
    assert {item.benchmark for item in openai} == {
        "TerminalBench 2.1",
        "GeneBench v1",
        "ExploitBench",
        "ExploitGym",
    }
    terminal_sol = next(
        item
        for item in openai
        if item.model_id == "openai/gpt-5.6-sol"
        and item.benchmark == "TerminalBench 2.1"
    )
    assert terminal_sol.score == 88.76
    assert terminal_sol.thinking_level == "max"
    assert terminal_sol.published_inference_setting == "max; code_mode=true"
    exploit_gym_harnesses = {
        item.harness for item in openai if item.benchmark == "ExploitGym"
    }
    assert exploit_gym_harnesses == {"2h", "6h"}


def test_mapped_thinking_levels_exist_in_the_router_catalog() -> None:
    catalog = load_official_eval_catalog()
    levels_by_model = {
        item.id: set(item.average_output_tokens)
        for item in built_in_router_model_catalog_entries()
    }

    assert all(
        item.thinking_level is None
        or item.thinking_level in levels_by_model[item.model_id]
        for item in catalog.observations
    )


def test_official_eval_sources_are_first_party_publishers() -> None:
    catalog = load_official_eval_catalog()
    owner_by_namespace = {
        "openai": ("OpenAI", "openai.com"),
        "anthropic": ("Anthropic", "www.anthropic.com"),
        "moonshotai": ("Moonshot AI", "www.kimi.com"),
        "xai": ("xAI", "x.ai"),
        "zai-org": ("Z.ai", "z.ai"),
    }

    for item in catalog.observations:
        namespace = item.model_id.split("/", 1)[0]
        assert (item.source.publisher, item.source.url.host) == owner_by_namespace[
            namespace
        ]
        assert "vals.ai" not in str(item.source.url)
        assert "artificialanalysis.ai" not in str(item.source.url)
