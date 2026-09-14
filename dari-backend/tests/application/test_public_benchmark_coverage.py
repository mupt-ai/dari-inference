from __future__ import annotations

import html
import json

import pytest

from agent_host.application.public_benchmark_evals.benchmarks.registry import (
    PUBLIC_BENCHMARK_EVALS,
)
from agent_host.application.public_benchmark_evals.model_mappings import (
    load_model_mapping_index,
    resolve_model_mapping,
)


def _extract(eval_id: str, source: str):
    config = PUBLIC_BENCHMARK_EVALS[eval_id]
    aliases = resolve_model_mapping(
        load_model_mapping_index(), source_id=config.source_id, eval_id=eval_id
    )
    return config.extractor(source, aliases)


@pytest.mark.parametrize(
    ("suffix", "field", "score", "expected"),
    [
        ("analyst_agent", "AA-AnalystAgent", 0.5125, 51.25),
        ("briefcase", "aaBriefcaseElo", [{"name": "mid", "value": 1562.01}], 1562.01),
        (
            "automationbench",
            "automationBenchScore",
            0.6849174806688876,
            68.49174806688876,
        ),
        (
            "enterprise_ops_gym",
            "EnterpriseOps-Gym-AA",
            0.474783646672635,
            47.4783646672635,
        ),
        ("gdp_pdf", "GDP.pdf", 0.31, 31),
        ("gpqa_diamond", "GPQA Diamond", 0.960606060606061, 96.0606060606061),
        ("harvey_lab", "Harvey LAB-AA", 0.93457808655377, 93.457808655377),
        ("mlcr", "MLCR-AA", 0.35, 35),
        ("mmmu_pro", "MMMU-Pro", 0.86878612716763, 86.878612716763),
        ("tau3_banking", "𝜏³-Banking", 0.414432989690722, 41.4432989690722),
        (
            "terminalbench_2_1",
            "Terminal-Bench v2.1",
            0.883895131086142,
            88.3895131086142,
        ),
        (
            "terminalbench_4_0",
            "Terminal-Bench v4.0",
            0.590909090909091,
            59.0909090909091,
        ),
    ],
)
def test_new_aa_boards_extract_only_their_published_metric(
    suffix, field, score, expected
) -> None:
    source = (
        '<script type="application/ld+json">'
        + json.dumps(
            {
                "data": [
                    {
                        "label": "GPT-6 Astra (max)",
                        "detailsUrl": "/models/gpt-6-astra",
                        field: score,
                    },
                    {
                        "label": "GPT-6 Astra (max)",
                        "detailsUrl": "/models/gpt-6-astra",
                        "answer": 999,
                    },
                ]
            }
        )
        + "</script>"
    )
    extraction = _extract(f"evl_public_aa_{suffix}", source)
    assert len(extraction.results) == 1
    assert extraction.results[0].score == pytest.approx(expected)
    assert extraction.results[0].thinking_level == "max"


@pytest.mark.parametrize("effort", ["max", "high", None])
def test_vals_opus_preserves_source_effort(effort) -> None:
    props = {
        "benchmarkView": {
            "default": {
                "tasks": {
                    "overall": {
                        "anthropic/claude-opus-5": {
                            "accuracy": 89.033,
                            "compute_effort": effort,
                        }
                    }
                }
            }
        }
    }
    source = (
        '<astro-island props="'
        + html.escape(json.dumps(props), quote=True)
        + '"></astro-island>'
    )
    extraction = _extract("evl_public_vals_live_code_bench", source)
    if effort is None:
        assert not extraction.results
        assert extraction.dropped_labels
    else:
        assert extraction.results[0].thinking_level == effort
        assert extraction.results[0].score == 89.033


@pytest.mark.parametrize(
    "suffix",
    [
        "biomysterybench",
        "code_migration",
        "cyber",
        "excel_modeling",
        "hlab",
        "ioi",
        "legal_research",
        "programbench",
        "proofbench",
        "public_benefits",
        "sage",
        "skillsbench",
        "srebench",
        "tax_agent",
        "index",
        "multimodal_index",
        "web_search",
    ],
)
def test_new_vals_boards_preserve_zero_and_require_effort(suffix) -> None:
    props = {
        "benchmarkView": {
            "default": {
                "tasks": {
                    "overall": {
                        "openai/gpt-6-astra": {
                            "accuracy": 0,
                            "reasoning_effort": "max",
                        },
                        "anthropic/claude-opus-5": {"accuracy": 10},
                        "zai/glm-5.3-flash": {
                            "accuracy": 20,
                            "reasoning_effort": "max",
                        },
                    }
                }
            }
        }
    }
    source = (
        '<astro-island props="'
        + html.escape(json.dumps(props), quote=True)
        + '"></astro-island>'
    )
    extraction = _extract(f"evl_public_vals_{suffix}", source)
    assert {
        (row.model_id, row.score, row.thinking_level) for row in extraction.results
    } == {
        ("openai/gpt-6-astra", 0, "max"),
        ("zai-org/GLM-5.3-Flash", 20, "max"),
    }
    assert len(extraction.dropped_labels) == 1


@pytest.mark.parametrize(
    ("suffix", "label", "effort", "score"),
    [
        ("drugdiscoverybench", "Claude Sonnet 5 (mini-swe-agent) max", "max", 50.04),
        ("enigma", "gpt-5.6-sol-high", "high", 37.12),
        ("prbench_finance", "gpt-5.6-sol (max)", "max", 50.45),
        ("prbench_legal", "Fable 5.1 (xHigh)", "xhigh", 51.6),
        ("hle", "Fable 5.1 (xhigh)", "xhigh", 46.5),
        ("hle_text", "Fable 5.1 (xhigh)", "xhigh", 46.8),
    ],
)
def test_new_scale_boards_preserve_explicit_settings(
    suffix, label, effort, score
) -> None:
    source = json.dumps({"entries": [{"model": label, "score": score}]}).replace(
        '"', '\\"'
    )
    extraction = _extract(f"evl_public_scale_{suffix}", source)
    assert len(extraction.results) == 1
    assert extraction.results[0].score == score
    assert extraction.results[0].thinking_level == effort


def test_designarena_preserves_explicit_settings() -> None:
    source = json.dumps(
        {
            "success": True,
            "data": [
                {"modelId": "gpt-5.6-sol", "elo": 1337},
                {"modelId": "gpt-5.6-sol-xhigh", "elo": 1354},
                {"modelId": "gpt-6-astra", "elo": 1372},
            ],
        }
    )
    extraction = _extract("evl_public_designarena_code_overall", source)
    assert {(row.thinking_level, row.score) for row in extraction.results} == {
        ("medium", 1337),
        ("xhigh", 1354),
        ("xhigh", 1372),
    }
    assert not extraction.unmapped_labels


@pytest.mark.parametrize(
    ("model_id", "expected_level"),
    [
        ("claude-opus-5", "max"),
        ("claude-sonnet-5", "max"),
        ("claude-fable-5", "max"),
        ("claude-fable-5-1", "max"),
        ("gpt-5.6-terra", "max"),
        ("gpt-5.6-luna", "max"),
        ("kimi-k3", "max"),
        ("glm-5.2", "max"),
        ("glm-5.3", "max"),
        ("deepseek-v4-1-flash", "max"),
        ("deepseek-v4-pro", "max"),
        ("deepseek-v4-flash-0731", "max"),
        ("muse-spark-1.2", "xhigh"),
        ("muse-spark-1.3", "xhigh"),
        ("muse-spark-1.3-max", "max"),
    ],
)
def test_designarena_unclear_settings_use_reviewed_max_assumption(
    model_id, expected_level
) -> None:
    source = json.dumps({"success": True, "data": [{"modelId": model_id, "elo": 1300}]})
    extraction = _extract("evl_public_designarena_code_overall", source)
    assert len(extraction.results) == 1
    assert extraction.results[0].thinking_level == expected_level
    assert extraction.results[0].score == 1300
