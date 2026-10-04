"""Vals AI benchmark extraction."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import html
import json
import math
import re

from agent_host.application.routing_model_catalog import (
    built_in_router_model_catalog_entries,
)
from agent_host.contracts import REASONING_EFFORT_VALUES

from agent_host.application.public_benchmark_evals.label_matching import (
    normalize_upstream_label,
)
from agent_host.application.public_benchmark_evals.types import (
    AliasMapping,
    PublicBenchmarkAlias,
    PublicBenchmarkExtraction,
    PublicBenchmarkResult,
)

SOURCE_ID = "vals_ai"
PROPS_PATTERN = re.compile(r'<astro-island[^>]+props="(?P<props>[^"]+)"')


def extract_vals_ai_results(
    source_text: str, model_aliases: AliasMapping
) -> PublicBenchmarkExtraction:
    overall_results, updated_at = _overall_results(source_text)
    if not overall_results:
        return PublicBenchmarkExtraction(results=())

    results: list[PublicBenchmarkResult] = []
    claimed_row_names: set[str] = set()
    dropped_labels: dict[str, str] = {}
    for model_id, aliases in model_aliases.items():
        for alias in aliases:
            match = _matching_row(overall_results, (alias,))
            if match is None:
                continue
            row_name, matched_alias = match
            row = overall_results[row_name]
            score = _accuracy(row)
            if score is None:
                dropped_labels.setdefault(
                    row_name, f"{row_name} -> {model_id}: missing accuracy"
                )
                continue
            thinking_level = matched_alias.thinking_level
            if thinking_level is None:
                thinking_level = _source_reported_thinking_level(model_id, row)
            if thinking_level is None:
                dropped_labels.setdefault(
                    row_name,
                    f"{row_name} -> {model_id}: unresolved thinking level",
                )
                continue
            claimed_row_names.add(row_name)
            dropped_labels.pop(row_name, None)
            results.append(
                PublicBenchmarkResult(
                    model_id=model_id,
                    score=score,
                    row_name=row_name,
                    date=_date(updated_at),
                    thinking_level=thinking_level,
                    cost_per_task=_cost_per_task(row),
                )
            )
    unmapped_labels = tuple(
        row_name
        for row_name in overall_results
        if row_name not in claimed_row_names and row_name not in dropped_labels
    )
    return PublicBenchmarkExtraction(
        results=tuple(results),
        unmapped_labels=unmapped_labels,
        dropped_labels=tuple(dropped_labels.values()),
    )


def _overall_results(
    source_text: str,
) -> tuple[Mapping[str, object] | None, str | None]:
    # Vals AI pages render more than one island with a `benchmarkView` prop:
    # a compact chart-header variant without the `default` view precedes the
    # full leaderboard, and only the full island's rows carry the reasoning
    # fields. Skip islands until one holds `benchmarkView.default.tasks.overall`.
    for match in PROPS_PATTERN.finditer(source_text):
        props = _decode_serialized_props(match.group("props"))
        if props is None:
            continue
        benchmark_view = _mapping_value(props, "benchmarkView")
        default_view = _mapping_value(benchmark_view, "default")
        tasks = _mapping_value(default_view, "tasks")
        overall = _mapping_value(tasks, "overall")
        if overall is None:
            continue
        metadata = _mapping_value(default_view, "metadata")
        return overall, _string_value(metadata, "updated")
    return None, None


def _decode_serialized_props(raw_props: str) -> Mapping[str, object] | None:
    try:
        parsed = json.loads(html.unescape(raw_props))
    except json.JSONDecodeError:
        return None
    decoded = _decode_astro_value(parsed)
    return decoded if isinstance(decoded, dict) else None


def _decode_astro_value(value: object) -> object:
    if isinstance(value, dict):
        return {key: _decode_astro_value(item) for key, item in value.items()}
    if not isinstance(value, list):
        return value
    if len(value) == 2 and isinstance(value[0], int):
        tag, item = value
        if tag == 1 and isinstance(item, list):
            return [_decode_astro_value(child) for child in item]
        if tag == 4 and isinstance(item, list):
            decoded_map: dict[object, object] = {}
            for pair in item:
                if isinstance(pair, list) and len(pair) == 2:
                    decoded_map[_decode_astro_value(pair[0])] = _decode_astro_value(
                        pair[1]
                    )
            return decoded_map
        return _decode_astro_value(item)
    return [_decode_astro_value(item) for item in value]


def _matching_row(
    overall_results: Mapping[str, object],
    aliases: Sequence[PublicBenchmarkAlias],
) -> tuple[str, PublicBenchmarkAlias] | None:
    rows_by_normalized_name: dict[str, str] = {}
    for row_name in overall_results:
        rows_by_normalized_name.setdefault(
            normalize_upstream_label(SOURCE_ID, row_name), row_name
        )
    for alias in aliases:
        row_name = rows_by_normalized_name.get(
            normalize_upstream_label(SOURCE_ID, alias.upstream_label)
        )
        if row_name is not None:
            return row_name, alias
    return None


def _mapping_value(value: object | None, field: str) -> Mapping[str, object] | None:
    if not isinstance(value, dict):
        return None
    child = value.get(field)
    return child if isinstance(child, dict) else None


def _string_value(value: object | None, field: str) -> str | None:
    if not isinstance(value, dict):
        return None
    child = value.get(field)
    return child if isinstance(child, str) and child else None


def _accuracy(row: object) -> float | None:
    if not isinstance(row, dict):
        return None
    value = row.get("accuracy")
    if isinstance(value, int | float):
        return float(value)
    return None


def _cost_per_task(row: object) -> float | None:
    if not isinstance(row, dict):
        return None
    value = row.get("cost_per_test")
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if math.isfinite(value) and value >= 0 else None


def _thinking_level(row: object) -> str | None:
    if not isinstance(row, dict):
        return None
    for field in ("reasoning_effort", "compute_effort"):
        value = row.get(field)
        if not isinstance(value, str):
            continue
        normalized = value.strip().lower()
        if normalized == "none":
            return "off"
        if normalized in REASONING_EFFORT_VALUES:
            return normalized
    if row.get("reasoning") is False:
        return "off"
    return None


def _source_reported_thinking_level(model_id: str, row: object) -> str | None:
    thinking_level = _thinking_level(row)
    if thinking_level is None:
        return None
    catalog_model = next(
        (
            entry
            for entry in built_in_router_model_catalog_entries()
            if entry.id == model_id
        ),
        None,
    )
    if catalog_model is None:
        return thinking_level
    thinking_level = (catalog_model.thinking_level_aliases or {}).get(
        thinking_level, thinking_level
    )
    supported_levels = catalog_model.supported_thinking_levels
    if supported_levels is not None and thinking_level not in supported_levels:
        return None
    return thinking_level


def _date(value: str | None) -> str | None:
    if not value:
        return None
    return value[:10]
