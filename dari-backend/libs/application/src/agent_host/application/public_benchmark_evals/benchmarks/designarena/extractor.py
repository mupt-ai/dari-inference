"""Extractor for the DesignArena UI Components leaderboard.

DesignArena exposes a public POST ``/api/leaderboard`` JSON endpoint (the same
one the Next.js client calls) instead of a GET-able HTML page. The service layer
POSTs the request body and hands the JSON response text to this extractor.

The leaderboard returns one row per ``modelId`` with an Elo score. DesignArena
does not publish per-row reasoning settings, so each reviewed alias maps a Dari
model slug at one exact reasoning level to the upstream ``modelId``. Higher Elo
is better.
"""

from __future__ import annotations

import json
from collections.abc import Mapping

from agent_host.application.public_benchmark_evals.label_matching import (
    normalize_upstream_label,
)
from agent_host.application.public_benchmark_evals.types import (
    AliasMapping,
    PublicBenchmarkExtraction,
    PublicBenchmarkResult,
)

SOURCE_ID = "designarena"


def extract_designarena_results(
    source_text: str, model_aliases: AliasMapping
) -> PublicBenchmarkExtraction:
    rows = _leaderboard_rows(source_text)
    results: list[PublicBenchmarkResult] = []
    claimed_labels: set[str] = set()
    for model_id, aliases in model_aliases.items():
        for alias in aliases:
            match = _matching_row(rows, alias.upstream_label)
            if match is None:
                continue
            claimed_labels.add(_model_id(match))
            score = _float_field(match, "elo")
            if score is None:
                continue
            results.append(
                PublicBenchmarkResult(
                    model_id=model_id,
                    score=score,
                    row_name=_model_id(match),
                    date=None,
                    thinking_level=alias.thinking_level,
                )
            )
    seen_labels: list[str] = []
    for row in rows:
        label = _model_id(row)
        if label and label not in claimed_labels and label not in seen_labels:
            seen_labels.append(label)
    return PublicBenchmarkExtraction(
        results=tuple(results), unmapped_labels=tuple(seen_labels)
    )


def _leaderboard_rows(source_text: str) -> tuple[Mapping[str, object], ...]:
    try:
        decoded = json.loads(source_text)
    except (json.JSONDecodeError, ValueError):
        return ()
    if not isinstance(decoded, Mapping):
        return ()
    data = decoded.get("data")
    if not isinstance(data, list):
        return ()
    return tuple(row for row in data if isinstance(row, Mapping))


def _matching_row(
    rows: tuple[Mapping[str, object], ...], upstream_label: str
) -> Mapping[str, object] | None:
    normalized_label = normalize_upstream_label(SOURCE_ID, upstream_label)
    for row in rows:
        if normalize_upstream_label(SOURCE_ID, _model_id(row)) == normalized_label:
            return row
    return None


def _model_id(row: Mapping[str, object]) -> str:
    value = row.get("modelId")
    return value if isinstance(value, str) else ""


def _float_field(row: Mapping[str, object], field: str) -> float | None:
    value = row.get(field)
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int | float):
        return float(value)
    return None
