"""Vals AI benchmark extraction."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import html
import json
import math
import re
from urllib.parse import urljoin, urlsplit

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


def vals_ai_benchmark_view_url(page_text: str, page_url: str) -> str | None:
    """Resolve the full leaderboard JSON a Vals AI benchmark page loads.

    Inline chart islands only carry a compact projection without the per-row
    effort fields; the `BenchmarkViewLoader` island names a content-hashed
    `benchmark_view_*.json` asset holding the full leaderboard.
    """
    for match in PROPS_PATTERN.finditer(page_text):
        try:
            props = json.loads(html.unescape(match.group("props")))
        except json.JSONDecodeError:
            continue
        if not isinstance(props, dict):
            continue
        # Astro serializes each prop as a [type, value] pair.
        prop = props.get("benchmarkViewUrl")
        if not (isinstance(prop, list) and len(prop) == 2 and isinstance(prop[1], str)):
            continue
        url = urljoin(page_url, prop[1])
        # Only follow assets on the page's own host.
        return url if urlsplit(url).netloc == urlsplit(page_url).netloc else None
    return None


def _overall_results(
    source_text: str,
) -> tuple[Mapping[str, object] | None, str | None]:
    try:
        view = json.loads(source_text)
    except json.JSONDecodeError:
        return None, None
    overall = _mapping_value(_mapping_value(view, "tasks"), "overall")
    return overall, _string_value(_mapping_value(view, "metadata"), "updated")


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
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if math.isfinite(value) else None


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
