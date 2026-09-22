from __future__ import annotations

from pathlib import Path

import pytest

from agent_host.application.public_benchmark_evals import (
    HIL_EVAL_ID,
    MCP_ATLAS_EVAL_ID,
    PublicBenchmarkAlias,
    SWE_ATLAS_QNA_EVAL_ID,
    SWE_ATLAS_TW_EVAL_ID,
    VALS_GPQA_EVAL_ID,
    VALS_MMLU_PRO_EVAL_ID,
    VALS_TERMINAL_BENCH_2_1_EVAL_ID,
)
from agent_host.application.public_benchmark_evals import model_mappings
from agent_host.application.public_benchmark_evals.model_mappings import (
    PublicBenchmarkMappingIndex,
    load_model_mapping_index,
    resolve_model_mapping,
)


def test_deploy_versioned_mapping_files_load_current_catalog_models() -> None:
    load_model_mapping_index.cache_clear()
    index = load_model_mapping_index()

    assert set(index.source_wide) == {
        "artificial_analysis",
        "scale_ai",
        "vals_ai",
        "designarena",
    }
    assert index.source_wide["artificial_analysis"]["openai/gpt-6-astra"] == {
        "low": "gpt-6-astra-low",
        "medium": "gpt-6-astra-medium",
        "high": "gpt-6-astra-high",
        "xhigh": "gpt-6-astra-xhigh",
        "max": "gpt-6-astra",
    }
    assert index.source_wide["artificial_analysis"]["openai/gpt-6-sol"] == {
        "off": "gpt-6-sol-non-reasoning",
        "low": "gpt-6-sol-low",
        "medium": "gpt-6-sol-medium",
        "high": "gpt-6-sol-high",
        "xhigh": "gpt-6-sol-xhigh",
        "max": "gpt-6-sol",
    }
    assert index.source_wide["artificial_analysis"]["openai/gpt-6-luna"] == {
        "off": "gpt-6-luna-non-reasoning",
        "low": "gpt-6-luna-low",
        "medium": "gpt-6-luna-medium",
        "high": "gpt-6-luna-high",
        "xhigh": "gpt-6-luna-xhigh",
        "max": "gpt-6-luna",
    }
    assert index.source_wide["artificial_analysis"]["openai/gpt-5.6-sol"] == {
        "off": "gpt-5-6-sol-non-reasoning",
        "low": "gpt-5-6-sol-low",
        "medium": "gpt-5-6-sol-medium",
        "high": "gpt-5-6-sol-high",
        "xhigh": "gpt-5-6-sol-xhigh",
        "max": "gpt-5-6-sol",
    }
    assert index.source_wide["artificial_analysis"]["anthropic/claude-sonnet-5"] == {
        "off": "claude-sonnet-5-non-reasoning",
        "low": "claude-sonnet-5-low",
        "medium": "claude-sonnet-5-medium",
        "high": "claude-sonnet-5-high",
        "xhigh": "claude-sonnet-5-xhigh",
        "max": "claude-sonnet-5",
    }
    assert index.source_wide["artificial_analysis"]["anthropic/claude-opus-5-5"] == {
        "low": "claude-opus-5-5-low",
        "medium": "claude-opus-5-5-medium",
        "high": "claude-opus-5-5-high",
        "xhigh": "claude-opus-5-5-xhigh",
        "max": "claude-opus-5-5",
    }
    assert index.source_wide["artificial_analysis"]["anthropic/claude-opus-5"] == {
        "low": "claude-opus-5-low",
        "medium": "claude-opus-5-medium",
        "high": "claude-opus-5-high",
        "xhigh": "claude-opus-5-xhigh",
        "max": "claude-opus-5",
    }
    assert index.source_wide["artificial_analysis"]["zai-org/GLM-5.3"] == {
        "max": "glm-5-3"
    }
    assert index.source_wide["artificial_analysis"]["zai-org/GLM-5.3-Flash"] == {
        "max": "glm-5-3-flash"
    }
    assert index.source_wide["artificial_analysis"]["xai/grok-4.6"] == {
        "medium": "grok-4-6-medium",
        "high": "grok-4-6",
        "xhigh": "grok-4-6-xhigh"
    }
    assert index.source_wide["artificial_analysis"]["xai/grok-4.7"] == {
        "medium": "grok-4-7-medium",
        "high": "grok-4-7",
        "xhigh": "grok-4-7-xhigh"
    }
    assert index.source_reported["vals_ai"]["openai/gpt-6-astra"] == (
        "openai/gpt-6-astra"
    )
    assert index.source_reported["vals_ai"]["zai-org/GLM-5.3"] == "zai/glm-5.3"
    assert index.source_reported["vals_ai"]["anthropic/claude-sonnet-5"] == (
        "anthropic/claude-sonnet-5"
    )
    assert index.source_reported["vals_ai"]["anthropic/claude-fable-5-1"] == (
        "anthropic/claude-fable-5-1"
    )
    assert index.source_reported["vals_ai"]["anthropic/claude-opus-5-5"] == (
        "anthropic/claude-opus-5-5"
    )
    assert index.source_reported["vals_ai"]["anthropic/claude-opus-5"] == (
        "anthropic/claude-opus-5"
    )
    assert index.source_wide["vals_ai"]["zai-org/GLM-5.2"] == {"max": "zai/glm-5.2"}
    assert (
        index.source_reported["vals_ai"]["deepseek-ai/DeepSeek-V4-Flash-0731"]
        == "deepseek/deepseek-v4-flash-0731"
    )
    assert index.source_reported["vals_ai"]["xai/grok-4.6"] == "grok/grok-4.6"
    assert index.source_reported["vals_ai"]["xai/grok-4.7"] == "grok/grok-4.7"
    assert index.eval_scoped[("scale_ai", HIL_EVAL_ID)]["openai/gpt-5.6-sol"] == {
        "medium": "GPT 5.6 Sol"
    }
    assert index.eval_scoped[("scale_ai", HIL_EVAL_ID)]["anthropic/claude-fable-5"] == {
        "high": "Claude Fable 5"
    }
    assert index.eval_scoped[("scale_ai", HIL_EVAL_ID)]["zai-org/GLM-5.2"] == {
        "max": "GLM 5.2"
    }
    assert index.eval_scoped[("vals_ai", VALS_TERMINAL_BENCH_2_1_EVAL_ID)][
        "anthropic/claude-fable-5"
    ] == {"max": "anthropic/claude-fable-5"}
    assert index.eval_scoped[("scale_ai", MCP_ATLAS_EVAL_ID)]["openai/gpt-5.6-sol"] == {
        "medium": "gpt-5.6 (sol)"
    }
    assert index.eval_scoped[("scale_ai", MCP_ATLAS_EVAL_ID)][
        "anthropic/claude-fable-5"
    ] == {"high": "Claude Fable 5"}
    assert index.eval_scoped[("scale_ai", SWE_ATLAS_QNA_EVAL_ID)][
        "openai/gpt-5.6-sol"
    ] == {"xhigh": "GPT-5.6-Sol (Codex) xHigh*"}
    assert index.eval_scoped[("scale_ai", SWE_ATLAS_QNA_EVAL_ID)][
        "anthropic/claude-fable-5"
    ] == {"xhigh": "Fable-5 (Claude Code) xHigh*"}
    assert index.eval_scoped[("scale_ai", SWE_ATLAS_TW_EVAL_ID)][
        "openai/gpt-5.6-sol"
    ] == {"xhigh": "GPT-5.6-Sol (Codex) xHigh*"}
    assert index.eval_scoped[("scale_ai", SWE_ATLAS_TW_EVAL_ID)][
        "anthropic/claude-fable-5"
    ] == {"xhigh": "Fable-5 (Claude Code) xHigh*"}
    configured_model_ids = (
        {model_id for scope in index.source_wide.values() for model_id in scope}
        | {model_id for scope in index.eval_scoped.values() for model_id in scope}
        | {model_id for scope in index.source_reported.values() for model_id in scope}
    )
    assert configured_model_ids.isdisjoint(
        {
            "openai/gpt-5.6-terra-pro",
            "openai/gpt-5.5",
            "openai/gpt-4.1-mini",
            "anthropic/claude-sonnet-4-6",
            "fireworks/deepseek-ai/DeepSeek-V4-Flash",
            "openai/o3",
            "openai/o4-mini",
            "openai/gpt-5.4-mini",
            "openai/gpt-5.4-nano",
            "anthropic/claude-haiku-4-5",
        }
    )


def test_resolve_model_mapping_merges_eval_scoped_overrides() -> None:
    index = PublicBenchmarkMappingIndex(
        source_wide={
            "vals_ai": {
                "openai/gpt-5.6-terra": {
                    "high": "gpt-5.6-terra-wide-high",
                    "medium": "gpt-5.6-terra-wide-medium",
                },
                "anthropic/claude-haiku-4-5": {"low": "haiku-wide"},
            }
        },
        eval_scoped={
            ("vals_ai", VALS_GPQA_EVAL_ID): {
                "openai/gpt-5.6-terra": {
                    "high": "gpt-5.6-terra-scoped-high",
                    "xhigh": "gpt-5.6-terra-scoped-xhigh",
                },
            }
        },
    )

    mapping = resolve_model_mapping(
        index, source_id="vals_ai", eval_id=VALS_GPQA_EVAL_ID
    )

    assert mapping["openai/gpt-5.6-terra"] == (
        PublicBenchmarkAlias("gpt-5.6-terra-scoped-high", "high"),
        PublicBenchmarkAlias("gpt-5.6-terra-wide-medium", "medium"),
        PublicBenchmarkAlias("gpt-5.6-terra-scoped-xhigh", "xhigh"),
    )
    assert mapping["anthropic/claude-haiku-4-5"] == (
        PublicBenchmarkAlias("haiku-wide", "low"),
    )

    other = resolve_model_mapping(
        index, source_id="vals_ai", eval_id=VALS_MMLU_PRO_EVAL_ID
    )
    assert other["openai/gpt-5.6-terra"] == (
        PublicBenchmarkAlias("gpt-5.6-terra-wide-high", "high"),
        PublicBenchmarkAlias("gpt-5.6-terra-wide-medium", "medium"),
    )


def test_resolve_model_mapping_marks_source_reported_aliases_for_extraction() -> None:
    index = PublicBenchmarkMappingIndex(
        source_wide={"vals_ai": {}},
        eval_scoped={},
        source_reported={"vals_ai": {"openai/gpt-5.6-terra": "openai/gpt-5.6-terra"}},
    )

    mapping = resolve_model_mapping(
        index, source_id="vals_ai", eval_id=VALS_GPQA_EVAL_ID
    )

    assert mapping["openai/gpt-5.6-terra"] == (
        PublicBenchmarkAlias("openai/gpt-5.6-terra", None),
    )


def test_resolve_model_mapping_combines_and_deduplicates_reviewed_aliases() -> None:
    index = PublicBenchmarkMappingIndex(
        source_wide={
            "vals_ai": {
                "openai/gpt-5.6-terra": {"medium": "OPENAI/GPT-5.6-Terra"},
            }
        },
        eval_scoped={
            ("vals_ai", VALS_GPQA_EVAL_ID): {
                "openai/gpt-5.6-terra": {"high": "openai/gpt-5.6-terra-factory"},
            }
        },
        source_reported={"vals_ai": {"openai/gpt-5.6-terra": "openai/gpt-5.6-terra"}},
    )

    model_mappings._validate_mapping_index(index)
    mapping = resolve_model_mapping(
        index, source_id="vals_ai", eval_id=VALS_GPQA_EVAL_ID
    )

    assert mapping["openai/gpt-5.6-terra"] == (
        PublicBenchmarkAlias("openai/gpt-5.6-terra-factory", "high"),
        PublicBenchmarkAlias("OPENAI/GPT-5.6-Terra", "medium"),
    )


@pytest.mark.parametrize(
    ("scope", "message"),
    [
        (
            {"openai/not-in-catalog": {"medium": "upstream"}},
            "not in the built-in router model catalog",
        ),
        ({"openai/gpt-5.6-terra": {}}, "has no upstream labels"),
        (
            {"openai/gpt-5.6-terra": {"extreme": "upstream"}},
            "Unsupported reasoning level",
        ),
        (
            {"openai/gpt-5.6-sol": {"minimal": "upstream"}},
            "is not supported",
        ),
        ({"openai/gpt-5.6-terra": {"medium": "  "}}, "Blank upstream label"),
    ],
)
def test_mapping_validation_rejects_invalid_source_wide_entries(
    scope: dict[str, dict[str, str]], message: str
) -> None:
    index = PublicBenchmarkMappingIndex(
        source_wide={"artificial_analysis": scope},
        eval_scoped={},
    )

    with pytest.raises(RuntimeError, match=message):
        model_mappings._validate_mapping_index(index)


def test_mapping_validation_rejects_normalized_label_collisions() -> None:
    index = PublicBenchmarkMappingIndex(
        source_wide={
            "artificial_analysis": {
                "openai/gpt-5.6-terra": {"medium": "duplicate-label"},
                "anthropic/claude-opus-5": {"medium": "duplicate-label"},
            }
        },
        eval_scoped={},
    )

    with pytest.raises(RuntimeError, match="conflicts with"):
        model_mappings._validate_mapping_index(index)


def test_mapping_validation_requires_scale_mappings_to_be_eval_scoped() -> None:
    index = PublicBenchmarkMappingIndex(
        source_wide={"scale_ai": {"openai/gpt-5.6-terra": {"medium": "GPT-5.6-Terra"}}},
        eval_scoped={},
    )

    with pytest.raises(RuntimeError, match="must be eval-scoped"):
        model_mappings._validate_mapping_index(index)


def test_mapping_validation_restricts_and_validates_source_reported_aliases() -> None:
    wrong_source = PublicBenchmarkMappingIndex(
        source_wide={"artificial_analysis": {}},
        eval_scoped={},
        source_reported={
            "artificial_analysis": {"openai/gpt-5.6-terra": "gpt-5-6-terra"}
        },
    )
    with pytest.raises(RuntimeError, match="only supported for Vals AI"):
        model_mappings._validate_mapping_index(wrong_source)

    missing_model = PublicBenchmarkMappingIndex(
        source_wide={"vals_ai": {}},
        eval_scoped={},
        source_reported={"vals_ai": {"openai/not-in-catalog": "upstream"}},
    )
    with pytest.raises(RuntimeError, match="not in the built-in router model catalog"):
        model_mappings._validate_mapping_index(missing_model)

    blank_label = PublicBenchmarkMappingIndex(
        source_wide={"vals_ai": {}},
        eval_scoped={},
        source_reported={"vals_ai": {"openai/gpt-5.6-terra": "  "}},
    )
    with pytest.raises(RuntimeError, match="Blank source-reported upstream label"):
        model_mappings._validate_mapping_index(blank_label)


def test_mapping_validation_rejects_cross_model_reported_collision() -> None:
    index = PublicBenchmarkMappingIndex(
        source_wide={
            "vals_ai": {"openai/gpt-5.6-terra": {"xhigh": "anthropic/claude-opus-5"}}
        },
        eval_scoped={},
        source_reported={
            "vals_ai": {"anthropic/claude-opus-5": "anthropic/claude-opus-5"}
        },
    )

    with pytest.raises(RuntimeError, match="overlaps source-wide"):
        model_mappings._validate_mapping_index(index)


def test_mapping_validation_rejects_unknown_and_wrong_source_evals() -> None:
    unknown_eval = PublicBenchmarkMappingIndex(
        source_wide={"scale_ai": {}},
        eval_scoped={("scale_ai", "evl_public_missing"): {}},
    )
    with pytest.raises(RuntimeError, match="Unknown public benchmark eval"):
        model_mappings._validate_mapping_index(unknown_eval)

    wrong_source = PublicBenchmarkMappingIndex(
        source_wide={"vals_ai": {}},
        eval_scoped={("vals_ai", HIL_EVAL_ID): {}},
    )
    with pytest.raises(RuntimeError, match="does not belong"):
        model_mappings._validate_mapping_index(wrong_source)


def test_mapping_validation_rejects_source_and_eval_label_overlap() -> None:
    index = PublicBenchmarkMappingIndex(
        source_wide={
            "vals_ai": {"openai/gpt-5.6-terra": {"medium": "OPENAI/GPT-5.6-Terra"}}
        },
        eval_scoped={
            ("vals_ai", VALS_GPQA_EVAL_ID): {
                "anthropic/claude-opus-5": {"medium": "openai/gpt-5.6-terra"}
            }
        },
    )

    with pytest.raises(RuntimeError, match="overlaps source-wide"):
        model_mappings._validate_mapping_index(index)


def test_invalid_mapping_file_reports_source_and_path(tmp_path: Path) -> None:
    path = tmp_path / "model-mappings.json"
    path.write_text('{"source_wide": {}, "unexpected": true}', encoding="utf-8")

    with pytest.raises(RuntimeError, match="artificial_analysis") as error:
        model_mappings._load_mapping_file("artificial_analysis", path)

    assert str(path) in str(error.value)
