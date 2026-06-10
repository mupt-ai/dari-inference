"""SWE-bench Verified mini-SWE-agent extraction."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime

from agent_host.application.public_benchmark_evals.types import (
    PublicBenchmarkResult,
)

from .model_aliases import SWE_BENCH_MODEL_ALIASES

LEADERBOARD_NAME = "Verified"
ROW_NAME_PREFIX = "mini-SWE-agent +"


def extract_results(payload: Mapping[str, object]) -> tuple[PublicBenchmarkResult, ...]:
    rows = _verified_mini_swe_rows(payload)
    results: list[PublicBenchmarkResult] = []
    for model_id, aliases in SWE_BENCH_MODEL_ALIASES.items():
        matches = [
            row for row in rows if _row_matches_any_alias(_row_name(row), aliases)
        ]
        selected = _best_row(matches)
        if selected is None:
            continue
        score = _float_field(selected, "resolved")
        if score is None:
            continue
        results.append(
            PublicBenchmarkResult(
                model_id=model_id,
                score=score,
                row_name=_row_name(selected),
                date=_string_field(selected, "date"),
            )
        )
    return tuple(results)


def _verified_mini_swe_rows(
    payload: Mapping[str, object],
) -> tuple[Mapping[str, object], ...]:
    leaderboards = payload.get("leaderboards")
    if not isinstance(leaderboards, list):
        return ()
    for leaderboard in leaderboards:
        if not isinstance(leaderboard, dict):
            continue
        if leaderboard.get("name") != LEADERBOARD_NAME:
            continue
        results = leaderboard.get("results")
        if not isinstance(results, list):
            return ()
        return tuple(
            row
            for row in results
            if isinstance(row, dict) and _row_name(row).startswith(ROW_NAME_PREFIX)
        )
    return ()


def _best_row(rows: Sequence[Mapping[str, object]]) -> Mapping[str, object] | None:
    if not rows:
        return None
    return max(
        rows, key=lambda row: (_float_field(row, "resolved") or 0.0, _date_key(row))
    )


def _date_key(row: Mapping[str, object]) -> datetime:
    date = _string_field(row, "date")
    if not date:
        return datetime.min
    try:
        return datetime.fromisoformat(date)
    except ValueError:
        return datetime.min


def _row_matches_any_alias(row_name: str, aliases: Sequence[str]) -> bool:
    normalized_row = _normalize_label(row_name)
    return any(
        _row_matches_alias(normalized_row, _normalize_label(alias)) for alias in aliases
    )


def _row_matches_alias(normalized_row: str, normalized_alias: str) -> bool:
    return normalized_row == normalized_alias or normalized_row.startswith(
        f"{normalized_alias} ("
    )


def _normalize_label(value: str) -> str:
    return " ".join(value.lower().replace("-", " ").replace("_", " ").split())


def _row_name(row: Mapping[str, object]) -> str:
    value = row.get("name")
    return value if isinstance(value, str) else ""


def _string_field(row: Mapping[str, object], field: str) -> str | None:
    value = row.get(field)
    if isinstance(value, str) and value:
        return value
    return None


def _float_field(row: Mapping[str, object], field: str) -> float | None:
    value = row.get(field)
    if isinstance(value, int | float):
        return float(value)
    return None
