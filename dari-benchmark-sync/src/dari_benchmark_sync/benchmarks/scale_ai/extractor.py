"""Helpers for Scale Labs leaderboard pages."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from datetime import datetime

from dari_benchmark_sync.label_matching import (
    normalize_upstream_label,
)
from dari_benchmark_sync.types import (
    AliasMapping,
    PublicBenchmarkAlias,
    PublicBenchmarkExtraction,
    PublicBenchmarkResult,
)

SOURCE_ID = "scale_ai"
ENTRIES_MARKER = '\\"entries\\":'


def extract_scale_leaderboard_results(
    source_text: str, model_aliases: AliasMapping, *, variant: str | None = None
) -> PublicBenchmarkExtraction:
    """Read the page's leaderboard, or the tab keyed ``variant`` on tabbed pages."""
    entries = _leaderboard_entries(source_text, variant)
    results: list[PublicBenchmarkResult] = []
    claimed_labels: set[str] = set()
    for model_id, aliases in model_aliases.items():
        for alias in aliases:
            matches = [
                (entry, alias)
                for entry in entries
                if _matching_alias(_model(entry), (alias,)) is not None
            ]
            claimed_labels.update(_model(entry) for entry, _ in matches)
            selected = _best_entry(matches)
            if selected is None:
                continue
            selected_entry, selected_alias = selected
            score = _float_field(selected_entry, "score")
            if score is None:
                continue
            results.append(
                PublicBenchmarkResult(
                    model_id=model_id,
                    score=score,
                    row_name=_model(selected_entry),
                    date=_date_field(selected_entry, "createdAt"),
                    thinking_level=selected_alias.thinking_level,
                )
            )
    seen_labels: list[str] = []
    for entry in entries:
        label = _model(entry)
        if label and label not in claimed_labels and label not in seen_labels:
            seen_labels.append(label)
    return PublicBenchmarkExtraction(
        results=tuple(results), unmapped_labels=tuple(seen_labels)
    )


def _leaderboard_entries(
    source_text: str, variant: str | None = None
) -> tuple[Mapping[str, object], ...]:
    start = 0
    if variant is not None:
        start = source_text.find(f'\\"key\\":\\"{variant}\\"')
        if start == -1:
            return ()
    marker_index = source_text.find(ENTRIES_MARKER, start)
    if marker_index == -1:
        return ()
    array_start = marker_index + len(ENTRIES_MARKER)
    array_end = _find_escaped_json_array_end(source_text, array_start)
    if array_end is None:
        return ()
    raw_entries = source_text[array_start:array_end].replace('\\"', '"')
    try:
        decoded = json.loads(raw_entries)
    except json.JSONDecodeError:
        return ()
    if not isinstance(decoded, list):
        return ()
    return tuple(entry for entry in decoded if isinstance(entry, dict))


def _find_escaped_json_array_end(source_text: str, array_start: int) -> int | None:
    depth = 0
    inside_string = False
    index = array_start
    while index < len(source_text):
        char = source_text[index]
        next_char = source_text[index + 1] if index + 1 < len(source_text) else ""
        if char == "\\" and next_char == '"':
            inside_string = not inside_string
            index += 2
            continue
        if not inside_string:
            if char == "[":
                depth += 1
            elif char == "]":
                depth -= 1
                if depth == 0:
                    return index + 1
        index += 1
    return None


def _best_entry(
    entries: Sequence[tuple[Mapping[str, object], PublicBenchmarkAlias]],
) -> tuple[Mapping[str, object], PublicBenchmarkAlias] | None:
    if not entries:
        return None
    return max(
        entries,
        key=lambda match: (
            _float_field(match[0], "score") or 0.0,
            _date_key(match[0]),
        ),
    )


def _date_key(entry: Mapping[str, object]) -> datetime:
    created_at = _string_field(entry, "createdAt")
    if not created_at:
        return datetime.min
    try:
        return datetime.fromisoformat(created_at)
    except ValueError:
        return datetime.min


def _matching_alias(
    model: str, aliases: Sequence[PublicBenchmarkAlias]
) -> PublicBenchmarkAlias | None:
    normalized_model = normalize_upstream_label(SOURCE_ID, model)
    for alias in aliases:
        if normalized_model == normalize_upstream_label(
            SOURCE_ID, alias.upstream_label
        ):
            return alias
    return None


def _model(entry: Mapping[str, object]) -> str:
    value = entry.get("model")
    return _clean_label(value) if isinstance(value, str) else ""


def _clean_label(value: str) -> str:
    return " ".join(value.replace("\\n", " ").split())


def _date_field(entry: Mapping[str, object], field: str) -> str | None:
    value = _string_field(entry, field)
    if not value:
        return None
    return value[:10]


def _string_field(entry: Mapping[str, object], field: str) -> str | None:
    value = entry.get(field)
    if isinstance(value, str) and value:
        return value
    return None


def _float_field(entry: Mapping[str, object], field: str) -> float | None:
    value = entry.get(field)
    if isinstance(value, int | float):
        return float(value)
    return None
