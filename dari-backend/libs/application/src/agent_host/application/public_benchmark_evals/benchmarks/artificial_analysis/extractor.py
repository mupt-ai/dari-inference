"""Artificial Analysis benchmark extraction."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import json
import math
import re

from agent_host.application.public_benchmark_evals.types import (
    AliasMapping,
    PublicBenchmarkExtraction,
    PublicBenchmarkPageFetcher,
    PublicBenchmarkResult,
)

MODEL_PAGE_URL = "https://artificialanalysis.ai/models/"

# Next.js streams server data as JSON string literals in these script chunks;
# a record can span chunks, so decode each literal and join them in order.
FLIGHT_CHUNK_PATTERN = re.compile(
    r'self\.__next_f\.push\(\[1,(?P<chunk>".*?")\]\)</script>', re.DOTALL
)
MODELS_ARRAY_PATTERN = re.compile(r'"initialModels":(?=\[)')


@dataclass(frozen=True, slots=True)
class ArtificialAnalysisBenchmarkSpec:
    # Dotted path to the score within an embedded model record.
    field: str
    multiplier: float
    # Record flag marking the score as Artificial Analysis's own imputation.
    estimated_flag: str | None = None
    cost_eval_slug: str | None = None


CRITPT_SPEC = ArtificialAnalysisBenchmarkSpec(
    field="critpt", multiplier=100, cost_eval_slug="critpt"
)
INTELLIGENCE_INDEX_SPEC = ArtificialAnalysisBenchmarkSpec(
    field="intelligenceIndex",
    multiplier=1,
    estimated_flag="intelligenceIndexIsEstimated",
)
LONG_CONTEXT_REASONING_SPEC = ArtificialAnalysisBenchmarkSpec(
    field="lcr",
    multiplier=100,
    cost_eval_slug="artificial-analysis-long-context-reasoning",
)
SCICODE_SPEC = ArtificialAnalysisBenchmarkSpec(
    field="scicode", multiplier=100, cost_eval_slug="scicode"
)
TERMINALBENCH_HARD_SPEC = ArtificialAnalysisBenchmarkSpec(
    field="terminalbenchHard", multiplier=100
)
HLE_SPEC = ArtificialAnalysisBenchmarkSpec(
    field="hle", multiplier=100, cost_eval_slug="humanitys-last-exam"
)
IFBENCH_SPEC = ArtificialAnalysisBenchmarkSpec(field="ifbench", multiplier=100)
GDPVAL_SPEC = ArtificialAnalysisBenchmarkSpec(
    field="gdpval", multiplier=1, cost_eval_slug="gdpval-aa"
)
OMNISCIENCE_SPEC = ArtificialAnalysisBenchmarkSpec(
    field="omniscience", multiplier=1, cost_eval_slug="omniscience"
)
TAU2_TELECOM_SPEC = ArtificialAnalysisBenchmarkSpec(field="tau2", multiplier=100)
ITBENCH_SPEC = ArtificialAnalysisBenchmarkSpec(field="itbenchSre", multiplier=100)
APEX_AGENTS_SPEC = ArtificialAnalysisBenchmarkSpec(field="apexAgents", multiplier=100)


def extract_critpt_results(
    source_text: str, model_aliases: AliasMapping
) -> PublicBenchmarkExtraction:
    return extract_artificial_analysis_results(source_text, CRITPT_SPEC, model_aliases)


def extract_intelligence_index_results(
    source_text: str, model_aliases: AliasMapping
) -> PublicBenchmarkExtraction:
    return extract_artificial_analysis_results(
        source_text, INTELLIGENCE_INDEX_SPEC, model_aliases
    )


def extract_long_context_reasoning_results(
    source_text: str, model_aliases: AliasMapping
) -> PublicBenchmarkExtraction:
    return extract_artificial_analysis_results(
        source_text, LONG_CONTEXT_REASONING_SPEC, model_aliases
    )


def extract_scicode_results(
    source_text: str, model_aliases: AliasMapping
) -> PublicBenchmarkExtraction:
    return extract_artificial_analysis_results(source_text, SCICODE_SPEC, model_aliases)


def extract_terminalbench_hard_results(
    source_text: str, model_aliases: AliasMapping
) -> PublicBenchmarkExtraction:
    return extract_artificial_analysis_results(
        source_text, TERMINALBENCH_HARD_SPEC, model_aliases
    )


def extract_hle_results(
    source_text: str, model_aliases: AliasMapping
) -> PublicBenchmarkExtraction:
    return extract_artificial_analysis_results(source_text, HLE_SPEC, model_aliases)


def extract_ifbench_results(
    source_text: str, model_aliases: AliasMapping
) -> PublicBenchmarkExtraction:
    return extract_artificial_analysis_results(source_text, IFBENCH_SPEC, model_aliases)


def extract_gdpval_results(
    source_text: str, model_aliases: AliasMapping
) -> PublicBenchmarkExtraction:
    return extract_artificial_analysis_results(source_text, GDPVAL_SPEC, model_aliases)


def extract_omniscience_results(
    source_text: str, model_aliases: AliasMapping
) -> PublicBenchmarkExtraction:
    return extract_artificial_analysis_results(
        source_text, OMNISCIENCE_SPEC, model_aliases
    )


def extract_tau2_telecom_results(
    source_text: str, model_aliases: AliasMapping
) -> PublicBenchmarkExtraction:
    return extract_artificial_analysis_results(
        source_text, TAU2_TELECOM_SPEC, model_aliases
    )


def extract_itbench_results(
    source_text: str, model_aliases: AliasMapping
) -> PublicBenchmarkExtraction:
    return extract_artificial_analysis_results(source_text, ITBENCH_SPEC, model_aliases)


def extract_apex_agents_results(
    source_text: str, model_aliases: AliasMapping
) -> PublicBenchmarkExtraction:
    return extract_artificial_analysis_results(
        source_text, APEX_AGENTS_SPEC, model_aliases
    )


async def load_model_pages(
    fetch: PublicBenchmarkPageFetcher, model_aliases: AliasMapping
) -> str:
    """The model pages that together carry every mapped model's scorecard.

    A model page embeds the scorecards of its own model, that model's other
    reasoning settings, and a default comparison set; no page embeds them all.
    So read the page of each mapped slug that no earlier page covered. A slug
    whose page is gone has no scores.
    """
    pages: list[str] = []
    covered: set[str] = set()
    slugs = {
        alias.upstream_label for aliases in model_aliases.values() for alias in aliases
    }
    for slug in sorted(slugs):
        if slug in covered:
            continue
        page = await fetch(f"{MODEL_PAGE_URL}{slug}")
        if page is None:
            continue
        pages.append(page)
        covered.update(_model_rows(page))
    return "\n".join(pages)


def extract_artificial_analysis_results(
    source_text: str,
    spec: ArtificialAnalysisBenchmarkSpec,
    model_aliases: AliasMapping,
) -> PublicBenchmarkExtraction:
    rows = _model_rows(source_text)
    scored_rows = {
        slug: (_row_name(row, slug), score)
        for slug, row in rows.items()
        if (score := _score(row, spec)) is not None
    }
    results: list[PublicBenchmarkResult] = []
    for model_id, aliases in model_aliases.items():
        for alias in aliases:
            scored_row = scored_rows.get(alias.upstream_label)
            if scored_row is None:
                continue
            row_name, score = scored_row
            results.append(
                PublicBenchmarkResult(
                    model_id=model_id,
                    score=score,
                    row_name=row_name,
                    date=None,
                    thinking_level=alias.thinking_level,
                    cost_per_task=_cost_per_task(
                        rows[alias.upstream_label], spec.cost_eval_slug
                    ),
                )
            )
    claimed_labels = {
        alias.upstream_label for aliases in model_aliases.values() for alias in aliases
    }
    return PublicBenchmarkExtraction(
        results=tuple(results),
        # The pages also carry models no alias claims; only current ones are
        # mapping candidates.
        unmapped_labels=tuple(
            slug
            for slug in scored_rows
            if slug not in claimed_labels and rows[slug].get("deprecated") is not True
        ),
    )


def _model_rows(source_text: str) -> Mapping[str, Mapping[str, object]]:
    try:
        payload = "".join(
            json.loads(match.group("chunk"))
            for match in FLIGHT_CHUNK_PATTERN.finditer(source_text)
        )
    except json.JSONDecodeError:
        return {}
    rows: dict[str, Mapping[str, object]] = {}
    decoder = json.JSONDecoder()
    for match in MODELS_ARRAY_PATTERN.finditer(payload):
        try:
            models, _ = decoder.raw_decode(payload, match.end())
        except json.JSONDecodeError:
            continue
        if not isinstance(models, list):
            continue
        for model in models:
            # Full scorecards carry an id; leaderboard projections omit it.
            if (
                isinstance(model, dict)
                and "id" in model
                and isinstance(model.get("slug"), str)
            ):
                rows.setdefault(model["slug"], model)
    return rows


def _score(
    row: Mapping[str, object], spec: ArtificialAnalysisBenchmarkSpec
) -> float | None:
    value: object = row
    for key in spec.field.split("."):
        if not isinstance(value, dict):
            return None
        value = value.get(key)
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    if spec.estimated_flag is not None and row.get(spec.estimated_flag) is True:
        return None
    return float(value) * spec.multiplier


def _cost_per_task(row: Mapping[str, object], eval_slug: str | None) -> float | None:
    if eval_slug is None:
        return None
    evaluations = row.get("intelligenceIndexEvaluations")
    if not isinstance(evaluations, list):
        return None
    for evaluation in evaluations:
        if not isinstance(evaluation, dict) or evaluation.get("slug") != eval_slug:
            continue
        value = evaluation.get("costPerTask")
        if isinstance(value, bool) or not isinstance(value, int | float):
            return None
        return float(value) if math.isfinite(value) and value >= 0 else None
    return None


def _row_name(row: Mapping[str, object], slug: str) -> str:
    # shortName keeps harness qualifiers such as "max with fallback".
    for key in ("shortName", "name"):
        name = row.get(key)
        if isinstance(name, str) and name:
            return name
    return slug
