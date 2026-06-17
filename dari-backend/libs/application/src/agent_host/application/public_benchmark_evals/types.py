"""Public benchmark eval extraction and sync types."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class PublicBenchmarkResult:
    model_id: str
    score: float
    row_name: str
    date: str | None


PublicBenchmarkExtractor = Callable[[str], tuple[PublicBenchmarkResult, ...]]


@dataclass(frozen=True, slots=True)
class PublicBenchmarkEvalConfig:
    id: str
    name: str
    description: str
    min_score: float
    max_score: float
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
