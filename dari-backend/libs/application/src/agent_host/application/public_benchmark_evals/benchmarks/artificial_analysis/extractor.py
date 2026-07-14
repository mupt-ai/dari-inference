"""Artificial Analysis benchmark extraction."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import json
import re

from agent_host.application.public_benchmark_evals.types import (
    AliasMapping,
    PublicBenchmarkAlias,
    PublicBenchmarkExtraction,
    PublicBenchmarkResult,
)

JSON_LD_PATTERN = re.compile(
    r'<script type="application/ld\+json">(?P<payload>.*?)</script>', re.DOTALL
)
MODEL_OBJECT_START = '{\\"additional_'


@dataclass(frozen=True, slots=True)
class ArtificialAnalysisBenchmarkSpec:
    field: str | None
    json_ld_field: str
    multiplier: float


CRITPT_SPEC = ArtificialAnalysisBenchmarkSpec(
    field="critpt", json_ld_field="CritPt Benchmark Leaderboard", multiplier=100
)
INTELLIGENCE_INDEX_SPEC = ArtificialAnalysisBenchmarkSpec(
    field="intelligence_index",
    json_ld_field="Artificial Analysis Intelligence Index",
    multiplier=1,
)
LONG_CONTEXT_REASONING_SPEC = ArtificialAnalysisBenchmarkSpec(
    field="lcr",
    json_ld_field="Artificial Analysis Long Context Reasoning Benchmark Leaderboard",
    multiplier=100,
)
SCICODE_SPEC = ArtificialAnalysisBenchmarkSpec(
    field="scicode", json_ld_field="SciCode Benchmark Leaderboard", multiplier=100
)
TERMINALBENCH_HARD_SPEC = ArtificialAnalysisBenchmarkSpec(
    field="terminalbench_hard",
    json_ld_field="Terminal-Bench Hard Benchmark Leaderboard",
    multiplier=100,
)
HLE_SPEC = ArtificialAnalysisBenchmarkSpec(
    field="hle",
    json_ld_field="Humanity's Last Exam Benchmark Leaderboard",
    multiplier=100,
)
IFBENCH_SPEC = ArtificialAnalysisBenchmarkSpec(
    field="ifbench", json_ld_field="IFBench Benchmark Leaderboard", multiplier=100
)
GDPVAL_SPEC = ArtificialAnalysisBenchmarkSpec(
    field="gdpval", json_ld_field="gdpvalAaElo", multiplier=1
)
OMNISCIENCE_SPEC = ArtificialAnalysisBenchmarkSpec(
    field="omniscience", json_ld_field="omniscienceAccuracy", multiplier=1
)
TAU2_TELECOM_SPEC = ArtificialAnalysisBenchmarkSpec(
    field="tau2",
    json_ld_field="𝜏²-Bench Telecom Benchmark Leaderboard",
    multiplier=100,
)
ITBENCH_SPEC = ArtificialAnalysisBenchmarkSpec(
    field=None,
    json_ld_field="ITBench-AA",
    multiplier=100,
)
APEX_AGENTS_SPEC = ArtificialAnalysisBenchmarkSpec(
    field="apex_agents",
    json_ld_field="APEX-Agents-AA Benchmark Leaderboard",
    multiplier=100,
)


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


def extract_artificial_analysis_results(
    source_text: str,
    spec: ArtificialAnalysisBenchmarkSpec,
    model_aliases: AliasMapping,
) -> PublicBenchmarkExtraction:
    json_ld_rows = _json_ld_rows(source_text, spec)
    results: list[PublicBenchmarkResult] = []
    for model_id, aliases in model_aliases.items():
        for alias in aliases:
            result, has_explicit_null_score = _metadata_result(
                source_text, spec, model_id, (alias,)
            )
            if result is None:
                if has_explicit_null_score:
                    continue
                result = _json_ld_result(json_ld_rows, spec, model_id, (alias,))
            if result is not None:
                results.append(result)
    claimed_labels = {
        alias.upstream_label for aliases in model_aliases.values() for alias in aliases
    }
    upstream_labels = (*_metadata_score_slugs(source_text, spec), *json_ld_rows.keys())
    return PublicBenchmarkExtraction(
        results=tuple(results),
        unmapped_labels=_unclaimed_labels(upstream_labels, claimed_labels),
    )


def _metadata_result(
    source_text: str,
    spec: ArtificialAnalysisBenchmarkSpec,
    model_id: str,
    aliases: Sequence[PublicBenchmarkAlias],
) -> tuple[PublicBenchmarkResult | None, bool]:
    if spec.field is None:
        return None, False
    field_pattern = re.compile(rf'\\"{re.escape(spec.field)}\\":(null|-?\d+(?:\.\d+)?)')
    has_explicit_null_score = False
    for alias in aliases:
        segment = _model_metadata_segment(source_text, alias.upstream_label)
        if segment is None:
            continue
        score, alias_has_explicit_null_score = _direct_score(
            segment, field_pattern, spec.multiplier
        )
        has_explicit_null_score = (
            has_explicit_null_score or alias_has_explicit_null_score
        )
        if score is None:
            continue
        return PublicBenchmarkResult(
            model_id=model_id,
            score=score,
            row_name=_metadata_row_name(segment, alias.upstream_label),
            date=None,
            thinking_level=alias.thinking_level,
        ), False
    return None, has_explicit_null_score


def _model_metadata_segment(source_text: str, alias: str) -> str | None:
    token = rf'\\"model_url\\":\\"/models/{re.escape(alias)}\\"'
    match = re.search(token, source_text)
    if match is None:
        return None
    return _metadata_segment_for_match(source_text, match)


def _metadata_score_slugs(
    source_text: str, spec: ArtificialAnalysisBenchmarkSpec
) -> tuple[str, ...]:
    if spec.field is None:
        return ()
    field_pattern = re.compile(rf'\\"{re.escape(spec.field)}\\":(null|-?\d+(?:\.\d+)?)')
    slugs: list[str] = []
    for match in re.finditer(
        r'\\"model_url\\":\\"/models/(?P<slug>[^"\\]+)\\"', source_text
    ):
        segment = _metadata_segment_for_match(source_text, match)
        if segment is None:
            continue
        score, _ = _direct_score(segment, field_pattern, spec.multiplier)
        slug = match.group("slug")
        if score is not None and slug not in slugs:
            slugs.append(slug)
    return tuple(slugs)


def _metadata_segment_for_match(source_text: str, match: re.Match[str]) -> str | None:
    start = source_text.rfind(MODEL_OBJECT_START, 0, match.start())
    if start == -1:
        return None
    end = _escaped_json_object_end(source_text, start)
    if end is None:
        return None
    return source_text[start:end]


def _unclaimed_labels(
    labels: Sequence[str], claimed_labels: set[str]
) -> tuple[str, ...]:
    unclaimed: list[str] = []
    for label in labels:
        if label in claimed_labels or label in unclaimed:
            continue
        unclaimed.append(label)
    return tuple(unclaimed)


def _escaped_json_object_end(source_text: str, start: int) -> int | None:
    depth = 0
    in_string = False
    index = start
    while index < len(source_text):
        if source_text.startswith(r"\\", index):
            index += 2
            continue
        if source_text.startswith(r"\"", index):
            in_string = not in_string
            index += 2
            continue
        char = source_text[index]
        if not in_string:
            if char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    return index + 1
        index += 1
    return None


def _direct_score(
    segment: str, field_pattern: re.Pattern[str], multiplier: float
) -> tuple[float | None, bool]:
    for match in field_pattern.finditer(segment):
        raw_value = match.group(1)
        if raw_value == "null":
            return None, True
        return float(raw_value) * multiplier, False
    return None, False


def _metadata_row_name(segment: str, alias: str) -> str:
    match = re.search(r'\\"name_and_creator_label\\":\\"(?P<name>[^"\\]+)', segment)
    if match is not None:
        return match.group("name").split(",", 1)[0]
    match = re.search(r'\\"name\\":\\"(?P<name>[^"\\]+)', segment)
    return match.group("name") if match is not None else alias


def _json_ld_rows(
    source_text: str, spec: ArtificialAnalysisBenchmarkSpec
) -> Mapping[str, tuple[str, float]]:
    rows: dict[str, tuple[str, float]] = {}
    for match in JSON_LD_PATTERN.finditer(source_text):
        try:
            payload = json.loads(match.group("payload"))
        except json.JSONDecodeError:
            continue
        data = payload.get("data")
        if not isinstance(data, list):
            continue
        for row in data:
            parsed = _json_ld_row(row, spec)
            if parsed is not None:
                rows[parsed[0]] = (parsed[1], parsed[2])
    return rows


def _json_ld_row(
    row: object, spec: ArtificialAnalysisBenchmarkSpec
) -> tuple[str, str, float] | None:
    if not isinstance(row, dict):
        return None
    details_url = row.get("detailsUrl")
    label = row.get("label")
    if not isinstance(details_url, str) or not isinstance(label, str):
        return None
    raw_value = row.get(spec.json_ld_field)
    score = _json_ld_score(raw_value)
    if score is None:
        return None
    return details_url.rstrip("/").rsplit("/", 1)[-1], label, score * spec.multiplier


def _json_ld_score(raw_value: object) -> float | None:
    if isinstance(raw_value, int | float):
        return float(raw_value)
    if not isinstance(raw_value, list):
        return None
    for item in raw_value:
        if not isinstance(item, dict):
            continue
        if item.get("name") != "mid":
            continue
        value = item.get("value")
        if isinstance(value, int | float):
            return float(value)
    return None


def _json_ld_result(
    rows: Mapping[str, tuple[str, float]],
    spec: ArtificialAnalysisBenchmarkSpec,
    model_id: str,
    aliases: Sequence[PublicBenchmarkAlias],
) -> PublicBenchmarkResult | None:
    for alias in aliases:
        row = rows.get(alias.upstream_label)
        if row is None:
            continue
        row_name, score = row
        return PublicBenchmarkResult(
            model_id=model_id,
            score=score,
            row_name=row_name,
            date=None,
            thinking_level=alias.thinking_level,
        )
    return None
