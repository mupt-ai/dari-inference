"""Public benchmark eval extraction and sync types."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class PublicBenchmarkAlias:
    upstream_label: str
    thinking_level: str | None


AliasMapping = Mapping[str, tuple[PublicBenchmarkAlias, ...]]
"""Dari model slug -> reviewed aliases; None means derive the level from the row."""


@dataclass(frozen=True, slots=True)
class PublicBenchmarkResult:
    model_id: str
    score: float
    row_name: str
    date: str | None
    thinking_level: str | None = None


@dataclass(frozen=True, slots=True)
class PublicBenchmarkExtraction:
    """Mapped score rows plus upstream labels no alias claimed."""

    results: tuple[PublicBenchmarkResult, ...]
    unmapped_labels: tuple[str, ...] = ()


PublicBenchmarkExtractor = Callable[[str, AliasMapping], PublicBenchmarkExtraction]


@dataclass(frozen=True, slots=True)
class PublicBenchmarkEvalConfig:
    id: str
    name: str
    description: str
    min_score: float
    max_score: float
    source_id: str
    source_name: str
    source_url: str
    harness: str
    extractor: PublicBenchmarkExtractor
    max_response_bytes: int
    timeout_seconds: float
    enabled: bool = True
    allow_empty_scores: bool = False


@dataclass(frozen=True, slots=True)
class PublicBenchmarkSyncResult:
    eval_id: str
    score_count: int
    inactive_score_count: int
    skipped: bool
    error: str | None = None
    unmapped_labels: tuple[str, ...] = field(default=())
