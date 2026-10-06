"""Extractor for SelfBench repository releases.

SelfBench publishes each released repository's results at
``GET https://selfbench.dev/api/public/results/{owner}/{name}`` as JSON: one
current release per publisher, each listing every tested setting (model,
harness, reasoning level) with its accuracy and model API cost per task.

Reviewed aliases map a Dari model slug at one reasoning level to the exact
SelfBench setting id (``catalogId|harness|reasoningLevel``), so one harness is
chosen per model. Only the configured publisher's release is read.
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

SOURCE_ID = "selfbench"


def extract_selfbench_results(
    source_text: str, model_aliases: AliasMapping, *, publisher: str
) -> PublicBenchmarkExtraction:
    release = _publisher_release(source_text, publisher)
    if release is None:
        return PublicBenchmarkExtraction(results=())
    settings = _settings(release)
    released_at = release.get("releasedAt")
    date = released_at[:10] if isinstance(released_at, str) else None
    results: list[PublicBenchmarkResult] = []
    claimed: set[str] = set()
    dropped: list[str] = []
    for model_id, aliases in model_aliases.items():
        for alias in aliases:
            label = normalize_upstream_label(SOURCE_ID, alias.upstream_label)
            setting = settings.get(label)
            if setting is None:
                continue
            claimed.add(label)
            accuracy = _number(setting.get("accuracy"))
            if accuracy is None:
                dropped.append(alias.upstream_label)
                continue
            results.append(
                PublicBenchmarkResult(
                    model_id=model_id,
                    score=accuracy,
                    row_name=_row_name(setting),
                    date=date,
                    thinking_level=alias.thinking_level,
                    cost_per_task=_number(setting.get("costPerTaskUsd")),
                )
            )
    return PublicBenchmarkExtraction(
        results=tuple(results),
        unmapped_labels=tuple(label for label in settings if label not in claimed),
        dropped_labels=tuple(dropped),
    )


def _publisher_release(
    source_text: str, publisher: str
) -> Mapping[str, object] | None:
    try:
        decoded = json.loads(source_text)
    except ValueError:
        return None
    lines = decoded.get("lines") if isinstance(decoded, Mapping) else None
    if not isinstance(lines, list):
        return None
    for line in lines:
        release = line.get("release") if isinstance(line, Mapping) else None
        if not isinstance(release, Mapping):
            continue
        owner = release.get("publisher")
        if isinstance(owner, Mapping) and owner.get("login") == publisher:
            return release
    return None


def _settings(release: Mapping[str, object]) -> dict[str, Mapping[str, object]]:
    settings = release.get("settings")
    if not isinstance(settings, list):
        return {}
    return {
        normalize_upstream_label(SOURCE_ID, setting["id"]): setting
        for setting in settings
        if isinstance(setting, Mapping) and isinstance(setting.get("id"), str)
    }


def _row_name(setting: Mapping[str, object]) -> str:
    model = setting.get("model")
    label = model.get("label") if isinstance(model, Mapping) else None
    name = label if isinstance(label, str) and label else str(setting["id"])
    return f"{name} ({setting.get('harness')}, {setting.get('reasoningLevel')})"


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)
