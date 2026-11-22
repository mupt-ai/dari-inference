"""Public benchmark eval extraction and sync types."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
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
    cost_per_task: float | None = None
    cost_per_task_estimated: bool = False


@dataclass(frozen=True, slots=True)
class PublicBenchmarkExtraction:
    """Mapped score rows plus upstream labels no alias claimed.

    ``dropped_labels`` records rows an alias *did* claim but that were still
    discarded (missing score, unresolvable thinking level, ...) so silent data
    loss is observable downstream.
    """

    results: tuple[PublicBenchmarkResult, ...]
    unmapped_labels: tuple[str, ...] = ()
    dropped_labels: tuple[str, ...] = ()


PublicBenchmarkExtractor = Callable[[str, AliasMapping], PublicBenchmarkExtraction]

PublicBenchmarkDataUrlResolver = Callable[[str, str], str | None]
"""(source page text, source page URL) -> URL of the data the extractor reads."""

PublicBenchmarkPageFetcher = Callable[[str], Awaitable[str | None]]
"""URL -> the page's text, or None when the source has no such page."""

PublicBenchmarkSourceLoader = Callable[
    [PublicBenchmarkPageFetcher, AliasMapping], Awaitable[str]
]
"""(page fetcher, aliases) -> the text the extractor reads."""


@dataclass(frozen=True, slots=True)
class PublicBenchmarkFetchRequest:
    """Optional non-default request shape for a benchmark source.

    Most sources expose their data at a GET-able URL. DesignArena's leaderboard
    requires a POST with a JSON body and a same-site Referer to a separate API
    endpoint, so the config carries that request shape separately from the
    human-facing ``source_url``. When ``url`` is set, the fetch client requests
    it instead of ``source_url``; otherwise the request is issued against
    ``source_url`` as usual.
    """

    method: str
    body: str | None = None
    headers: Mapping[str, str] = field(default_factory=dict)
    url: str | None = None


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
    fetch_request: PublicBenchmarkFetchRequest | None = None
    # Set when the source page only links to its leaderboard data: the service
    # fetches the page, resolves the data URL from it, and extracts the data.
    resolve_data_url: PublicBenchmarkDataUrlResolver | None = None
    # Set when the source spreads its scores over several pages: the loader
    # fetches the pages the mapped models need, in place of ``source_url``.
    load_source: PublicBenchmarkSourceLoader | None = None


@dataclass(frozen=True, slots=True)
class PublicBenchmarkSyncResult:
    eval_id: str
    score_count: int
    inactive_score_count: int
    skipped: bool
    error: str | None = None
    unmapped_labels: tuple[str, ...] = field(default=())
    dropped_labels: tuple[str, ...] = field(default=())
