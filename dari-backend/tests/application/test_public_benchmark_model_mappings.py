from __future__ import annotations

from pathlib import Path

import pytest

from agent_host.application.public_benchmark_evals import (
    HIL_EVAL_ID,
    MCP_ATLAS_EVAL_ID,
    PublicBenchmarkAlias,
    SWE_ATLAS_QNA_EVAL_ID,
    SWE_ATLAS_REFACTORING_EVAL_ID,
    SWE_ATLAS_TW_EVAL_ID,
    VALS_GPQA_EVAL_ID,
    VALS_MMLU_PRO_EVAL_ID,
    VALS_SWE_BENCH_VERIFIED_EVAL_ID,
    VALS_TERMINAL_BENCH_2_1_EVAL_ID,
    VALS_VIBE_CODE_BENCH_EVAL_ID,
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
    assert index.source_wide["artificial_analysis"]["anthropic/claude-opus-5"] == {
        "low": "claude-opus-5-low",
        "medium": "claude-opus-5-medium",
        "high": "claude-opus-5-high",
        "xhigh": "claude-opus-5-xhigh",
        "max": "claude-opus-5",
    }
    assert index.source_wide["artificial_analysis"]["fireworks/moonshotai/Kimi-K3"] == {
        "low": "kimi-k3-low",
        "max": "kimi-k3",
    }
    assert index.source_wide["artificial_analysis"]["meta/muse-spark-1.1"] == {
        "xhigh": "muse-spark-1-1"
    }
    assert index.source_reported["vals_ai"]["anthropic/claude-sonnet-5"] == (
        "anthropic/claude-sonnet-5"
    )
    assert index.source_wide["vals_ai"]["anthropic/claude-opus-5"] == {
        "high": "anthropic/claude-opus-5"
    }
    assert index.source_wide["vals_ai"]["fireworks/moonshotai/Kimi-K3"] == {
        "max": "kimi/kimi-k3"
    }
    assert index.source_wide["vals_ai"]["fireworks/zai-org/GLM-5.2"] == {
        "max": "zai/glm-5.2"
    }
    assert (
        index.source_reported["vals_ai"]["fireworks/deepseek-ai/DeepSeek-V4-Flash-0731"]
        == "deepseek/deepseek-v4-flash-0731"
    )
    assert index.source_reported["vals_ai"]["meta/muse-spark-1.1"] == (
        "meta/muse_spark_1_1"
    )
    assert index.eval_scoped[("scale_ai", HIL_EVAL_ID)]["openai/gpt-5.5"] == {
        "medium": "GPT-5.5"
    }
    assert index.eval_scoped[("scale_ai", HIL_EVAL_ID)]["openai/gpt-5.6-sol"] == {
        "medium": "GPT 5.6 Sol"
    }
    assert index.eval_scoped[("scale_ai", HIL_EVAL_ID)]["anthropic/claude-fable-5"] == {
        "high": "Claude Fable 5"
    }
    assert index.eval_scoped[("scale_ai", HIL_EVAL_ID)][
        "anthropic/claude-opus-4-8"
    ] == {"off": "Claude Opus 4.8"}
    assert index.eval_scoped[("scale_ai", HIL_EVAL_ID)][
        "fireworks/zai-org/GLM-5.2"
    ] == {"max": "GLM 5.2"}
    assert index.source_reported["vals_ai"]["openai/gpt-5.5"] == ("openai/gpt-5.5")
    assert index.source_wide["vals_ai"]["openai/gpt-4.1-mini"] == {
        "off": "openai/gpt-4.1-mini-2025-04-14"
    }
    assert index.eval_scoped[("vals_ai", VALS_TERMINAL_BENCH_2_1_EVAL_ID)][
        "anthropic/claude-fable-5"
    ] == {"max": "anthropic/claude-fable-5"}
    assert index.eval_scoped[("vals_ai", VALS_SWE_BENCH_VERIFIED_EVAL_ID)][
        "openai/gpt-5.5"
    ] == {"medium": "openai/gpt-5.5-factory"}
    assert index.eval_scoped[("vals_ai", VALS_VIBE_CODE_BENCH_EVAL_ID)][
        "anthropic/claude-sonnet-4-6"
    ] == {"high": "anthropic/claude-sonnet-4-6-claude-code"}
    assert index.eval_scoped[("scale_ai", MCP_ATLAS_EVAL_ID)]["openai/gpt-5.6-sol"] == {
        "medium": "gpt-5.6 (sol)"
    }
    assert index.eval_scoped[("scale_ai", MCP_ATLAS_EVAL_ID)][
        "anthropic/claude-fable-5"
    ] == {"high": "Claude Fable 5"}
    assert index.eval_scoped[("scale_ai", MCP_ATLAS_EVAL_ID)][
        "fireworks/moonshotai/Kimi-K3"
    ] == {"max": "kimi-k3 (max)"}
    assert index.eval_scoped[("scale_ai", SWE_ATLAS_QNA_EVAL_ID)][
        "anthropic/claude-sonnet-4-6"
    ] == {"high": "Sonnet 4.6 (Claude Code)"}
    assert index.eval_scoped[("scale_ai", SWE_ATLAS_QNA_EVAL_ID)][
        "openai/gpt-5.6-sol"
    ] == {"xhigh": "GPT-5.6-Sol (Codex) xHigh*"}
    assert index.eval_scoped[("scale_ai", SWE_ATLAS_QNA_EVAL_ID)][
        "anthropic/claude-fable-5"
    ] == {"xhigh": "Fable-5 (Claude Code) xHigh*"}
    assert index.eval_scoped[("scale_ai", SWE_ATLAS_REFACTORING_EVAL_ID)][
        "anthropic/claude-opus-4-8"
    ] == {"high": "Opus 4.8 (Claude Code)"}
    assert index.eval_scoped[("scale_ai", SWE_ATLAS_TW_EVAL_ID)][
        "anthropic/claude-sonnet-4-6"
    ] == {"high": "Sonnet-4.6 (Claude Code)"}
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
            "openai/gpt-5.5-pro",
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
                "openai/gpt-5.5": {
                    "high": "gpt-5.5-wide-high",
                    "medium": "gpt-5.5-wide-medium",
                },
                "anthropic/claude-haiku-4-5": {"low": "haiku-wide"},
            }
        },
        eval_scoped={
            ("vals_ai", VALS_GPQA_EVAL_ID): {
                "openai/gpt-5.5": {
                    "high": "gpt-5.5-scoped-high",
                    "xhigh": "gpt-5.5-scoped-xhigh",
                },
            }
        },
    )

    mapping = resolve_model_mapping(
        index, source_id="vals_ai", eval_id=VALS_GPQA_EVAL_ID
    )

    assert mapping["openai/gpt-5.5"] == (
        PublicBenchmarkAlias("gpt-5.5-scoped-high", "high"),
        PublicBenchmarkAlias("gpt-5.5-wide-medium", "medium"),
        PublicBenchmarkAlias("gpt-5.5-scoped-xhigh", "xhigh"),
    )
    assert mapping["anthropic/claude-haiku-4-5"] == (
        PublicBenchmarkAlias("haiku-wide", "low"),
    )

    other = resolve_model_mapping(
        index, source_id="vals_ai", eval_id=VALS_MMLU_PRO_EVAL_ID
    )
    assert other["openai/gpt-5.5"] == (
        PublicBenchmarkAlias("gpt-5.5-wide-high", "high"),
        PublicBenchmarkAlias("gpt-5.5-wide-medium", "medium"),
    )


def test_resolve_model_mapping_marks_source_reported_aliases_for_extraction() -> None:
    index = PublicBenchmarkMappingIndex(
        source_wide={"vals_ai": {}},
        eval_scoped={},
        source_reported={"vals_ai": {"openai/gpt-5.5": "openai/gpt-5.5"}},
    )

    mapping = resolve_model_mapping(
        index, source_id="vals_ai", eval_id=VALS_GPQA_EVAL_ID
    )

    assert mapping["openai/gpt-5.5"] == (PublicBenchmarkAlias("openai/gpt-5.5", None),)


def test_resolve_model_mapping_combines_and_deduplicates_reviewed_aliases() -> None:
    index = PublicBenchmarkMappingIndex(
        source_wide={
            "vals_ai": {
                "openai/gpt-5.5": {"medium": "OPENAI/GPT-5.5"},
            }
        },
        eval_scoped={
            ("vals_ai", VALS_GPQA_EVAL_ID): {
                "openai/gpt-5.5": {"high": "openai/gpt-5.5-factory"},
            }
        },
        source_reported={"vals_ai": {"openai/gpt-5.5": "openai/gpt-5.5"}},
    )

    model_mappings._validate_mapping_index(index)
    mapping = resolve_model_mapping(
        index, source_id="vals_ai", eval_id=VALS_GPQA_EVAL_ID
    )

    assert mapping["openai/gpt-5.5"] == (
        PublicBenchmarkAlias("openai/gpt-5.5-factory", "high"),
        PublicBenchmarkAlias("OPENAI/GPT-5.5", "medium"),
    )


@pytest.mark.parametrize(
    ("scope", "message"),
    [
        (
            {"openai/not-in-catalog": {"medium": "upstream"}},
            "not in the built-in router model catalog",
        ),
        ({"openai/gpt-5.5": {}}, "has no upstream labels"),
        (
            {"openai/gpt-5.5": {"extreme": "upstream"}},
            "Unsupported reasoning level",
        ),
        (
            {"openai/gpt-4.1-mini": {"medium": "upstream"}},
            "is not supported",
        ),
        ({"openai/gpt-5.5": {"medium": "  "}}, "Blank upstream label"),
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
                "openai/gpt-5.5": {"medium": "duplicate-label"},
                "anthropic/claude-opus-4-8": {"medium": "duplicate-label"},
            }
        },
        eval_scoped={},
    )

    with pytest.raises(RuntimeError, match="conflicts with"):
        model_mappings._validate_mapping_index(index)


def test_mapping_validation_requires_scale_mappings_to_be_eval_scoped() -> None:
    index = PublicBenchmarkMappingIndex(
        source_wide={"scale_ai": {"openai/gpt-5.5": {"medium": "GPT-5.5"}}},
        eval_scoped={},
    )

    with pytest.raises(RuntimeError, match="must be eval-scoped"):
        model_mappings._validate_mapping_index(index)


def test_mapping_validation_restricts_and_validates_source_reported_aliases() -> None:
    wrong_source = PublicBenchmarkMappingIndex(
        source_wide={"artificial_analysis": {}},
        eval_scoped={},
        source_reported={"artificial_analysis": {"openai/gpt-5.5": "gpt-5-5"}},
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
        source_reported={"vals_ai": {"openai/gpt-5.5": "  "}},
    )
    with pytest.raises(RuntimeError, match="Blank source-reported upstream label"):
        model_mappings._validate_mapping_index(blank_label)


def test_mapping_validation_rejects_cross_model_reported_collision() -> None:
    index = PublicBenchmarkMappingIndex(
        source_wide={
            "vals_ai": {"openai/gpt-5.5": {"xhigh": "anthropic/claude-opus-4-8"}}
        },
        eval_scoped={},
        source_reported={
            "vals_ai": {"anthropic/claude-opus-4-8": "anthropic/claude-opus-4-8"}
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
        source_wide={"vals_ai": {"openai/gpt-5.5": {"medium": "OPENAI/GPT-5.5"}}},
        eval_scoped={
            ("vals_ai", VALS_GPQA_EVAL_ID): {
                "anthropic/claude-opus-4-8": {"medium": "openai/gpt-5.5"}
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
