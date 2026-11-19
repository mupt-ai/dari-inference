"""Public benchmark eval synchronization."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from statistics import median
from typing import Protocol

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.db import Eval, EvalScore
from agent_host.domain import generate_prefixed_id

from .benchmarks.registry import PUBLIC_BENCHMARK_EVALS
from .model_mappings import load_model_mapping_index, resolve_model_mapping
from .metadata import (
    PUBLIC_BENCHMARK_METADATA_KEY,
    PUBLIC_BENCHMARK_SYNC_STATUS_ACTIVE,
    PUBLIC_BENCHMARK_SYNC_STATUS_INACTIVE,
    PUBLIC_BENCHMARK_SYNC_STATUS_KEY,
)
from .types import (
    AliasMapping,
    PublicBenchmarkEvalConfig,
    PublicBenchmarkFetchRequest,
    PublicBenchmarkResult,
    PublicBenchmarkSourceLoader,
    PublicBenchmarkSyncResult,
)

# Internal sort/dedup key only; an absent legacy level must not collide with
# the explicit "medium" rows produced by the level-aware extractors.
_UNSPECIFIED_THINKING_LEVEL_KEY = ""
_FETCH_MAX_ATTEMPTS = 3
_FETCH_RETRY_DELAY_SECONDS = (0.5, 1.0)
# Public benchmark hosts can briefly return a CDN/route 404 while publishing a
# new leaderboard page. Retrying these alongside the usual transient failures
# keeps one upstream rollout from failing the production sync.
_RETRYABLE_HTTP_STATUS_CODES = frozenset({404, 408, 425, 429, 500, 502, 503, 504})


class BenchmarkFetchError(Exception):
    """Raised when a public benchmark source cannot be fetched safely."""


class BenchmarkSourceTooLargeError(BenchmarkFetchError):
    """Raised when a public benchmark source exceeds its configured size cap."""


class BenchmarkSourceNotFoundError(BenchmarkFetchError):
    """Raised when a public benchmark source still answers 404 after retries."""


class BenchmarkSyncError(Exception):
    """Raised when a public benchmark extractor/config is malformed."""

    def __init__(
        self,
        message: str,
        *,
        unmapped_labels: Sequence[str] = (),
        dropped_labels: Sequence[str] = (),
    ) -> None:
        super().__init__(message)
        self.unmapped_labels = tuple(unmapped_labels)
        self.dropped_labels = tuple(dropped_labels)


class BenchmarkFetchClient(Protocol):
    async def fetch_text(
        self,
        url: str,
        *,
        max_bytes: int,
        timeout_seconds: float,
        request: PublicBenchmarkFetchRequest | None = None,
    ) -> str: ...


# Loaded source text by loader and mapped upstream labels: evals that read the
# same pages for the same models share one load per sync.
_LoadedSources = dict[tuple[PublicBenchmarkSourceLoader, frozenset[str]], str]


@dataclass(frozen=True, slots=True)
class _BenchmarkSyncPlan:
    config: PublicBenchmarkEvalConfig
    scores: tuple[PublicBenchmarkResult, ...]
    unmapped_labels: tuple[str, ...]
    dropped_labels: tuple[str, ...]


class HttpxBenchmarkFetchClient:
    async def fetch_text(
        self,
        url: str,
        *,
        max_bytes: int,
        timeout_seconds: float,
        request: PublicBenchmarkFetchRequest | None = None,
    ) -> str:
        method = request.method.upper() if request is not None else "GET"
        headers = dict(request.headers) if request is not None else {}
        content = (
            request.body if request is not None and request.body is not None else None
        )
        request_url = request.url if request is not None and request.url else url
        for attempt in range(_FETCH_MAX_ATTEMPTS):
            chunks: list[bytes] = []
            total = 0
            try:
                async with httpx.AsyncClient(
                    follow_redirects=True, timeout=timeout_seconds
                ) as client:
                    async with client.stream(
                        method, request_url, headers=headers, content=content
                    ) as response:
                        response.raise_for_status()
                        async for chunk in response.aiter_bytes():
                            total += len(chunk)
                            if total > max_bytes:
                                raise BenchmarkSourceTooLargeError(
                                    "Public benchmark source exceeded size limit."
                                )
                            chunks.append(chunk)
                return b"".join(chunks).decode("utf-8")
            except httpx.HTTPStatusError as exc:
                retryable = exc.response.status_code in _RETRYABLE_HTTP_STATUS_CODES
                if not retryable or attempt == _FETCH_MAX_ATTEMPTS - 1:
                    if exc.response.status_code == 404:
                        raise BenchmarkSourceNotFoundError(str(exc)) from exc
                    raise BenchmarkFetchError(str(exc)) from exc
            except httpx.HTTPError as exc:
                if attempt == _FETCH_MAX_ATTEMPTS - 1:
                    raise BenchmarkFetchError(str(exc)) from exc
            except UnicodeDecodeError as exc:
                raise BenchmarkFetchError(str(exc)) from exc

            await asyncio.sleep(_FETCH_RETRY_DELAY_SECONDS[attempt])

        raise AssertionError("Benchmark fetch retry loop ended unexpectedly.")


class PublicBenchmarkEvalService:
    def __init__(
        self,
        fetch_client: BenchmarkFetchClient | None = None,
        *,
        configs: Mapping[str, PublicBenchmarkEvalConfig] | None = None,
    ) -> None:
        self._fetch_client = fetch_client or HttpxBenchmarkFetchClient()
        self._configs = PUBLIC_BENCHMARK_EVALS if configs is None else configs

    async def sync_all(
        self,
        session: AsyncSession,
        *,
        strict: bool = False,
    ) -> tuple[PublicBenchmarkSyncResult, ...]:
        results: list[PublicBenchmarkSyncResult] = []
        configs = tuple(self._configs.values())
        configured_eval_ids = set(self._configs)
        for config in configs:
            _validate_config(config)

        mapping_index = load_model_mapping_index()
        plans: list[_BenchmarkSyncPlan] = []
        loaded: _LoadedSources = {}
        for config in configs:
            if not config.enabled:
                continue
            aliases = resolve_model_mapping(
                mapping_index, source_id=config.source_id, eval_id=config.id
            )
            try:
                plans.append(await self._build_sync_plan(config, aliases, loaded))
            except BenchmarkFetchError as exc:
                # An unreachable source keeps its last synced scores. Strict
                # mode fails only on sources we fetched but could not read.
                results.append(
                    PublicBenchmarkSyncResult(
                        eval_id=config.id,
                        score_count=0,
                        inactive_score_count=0,
                        skipped=True,
                        error=_safe_fetch_error_code(exc),
                    )
                )
            except BenchmarkSyncError as exc:
                if strict:
                    raise
                results.append(
                    PublicBenchmarkSyncResult(
                        eval_id=config.id,
                        score_count=0,
                        inactive_score_count=0,
                        skipped=True,
                        error="sync_failed",
                        unmapped_labels=exc.unmapped_labels,
                        dropped_labels=exc.dropped_labels,
                    )
                )

        config_state_changed = False
        for config in configs:
            if not config.enabled:
                config_state_changed = (
                    await _soft_delete_public_benchmark_eval(session, config.id)
                    or config_state_changed
                )
                results.append(
                    PublicBenchmarkSyncResult(
                        eval_id=config.id,
                        score_count=0,
                        inactive_score_count=0,
                        skipped=True,
                    )
                )
        removed_eval_ids = await _soft_delete_removed_public_benchmark_evals(
            session, configured_eval_ids
        )
        for eval_id in removed_eval_ids:
            results.append(
                PublicBenchmarkSyncResult(
                    eval_id=eval_id,
                    score_count=0,
                    inactive_score_count=0,
                    skipped=True,
                )
            )
        for plan in _impute_task_costs(plans):
            results.append(await _apply_sync_plan(session, plan))
        if config_state_changed or removed_eval_ids or plans:
            await session.commit()
        return tuple(results)

    async def sync_one(
        self,
        session: AsyncSession,
        config: PublicBenchmarkEvalConfig,
    ) -> PublicBenchmarkSyncResult:
        _validate_config(config)
        mapping_index = load_model_mapping_index()
        aliases = resolve_model_mapping(
            mapping_index, source_id=config.source_id, eval_id=config.id
        )
        result = await _apply_sync_plan(
            session, await self._build_sync_plan(config, aliases, {})
        )
        await session.commit()
        return result

    async def _build_sync_plan(
        self,
        config: PublicBenchmarkEvalConfig,
        aliases: AliasMapping,
        loaded: _LoadedSources,
    ) -> _BenchmarkSyncPlan:
        if config.load_source is not None:
            source_text = await self._load_source(config, aliases, loaded)
        else:
            source_text = await self._fetch_client.fetch_text(
                config.source_url,
                max_bytes=config.max_response_bytes,
                timeout_seconds=config.timeout_seconds,
                request=config.fetch_request,
            )
        if config.resolve_data_url is not None:
            data_url = config.resolve_data_url(source_text, config.source_url)
            if data_url is None:
                raise BenchmarkSyncError(
                    f"Public benchmark {config.id!r} page has no leaderboard data URL."
                )
            source_text = await self._fetch_client.fetch_text(
                data_url,
                max_bytes=config.max_response_bytes,
                timeout_seconds=config.timeout_seconds,
            )
        extraction = config.extractor(source_text, aliases)
        if not extraction.results and not config.allow_empty_scores:
            message = f"Public benchmark {config.id!r} produced no mapped score rows."
            raise BenchmarkSyncError(
                message,
                unmapped_labels=extraction.unmapped_labels,
                dropped_labels=extraction.dropped_labels,
            )
        return _BenchmarkSyncPlan(
            config=config,
            scores=extraction.results,
            unmapped_labels=extraction.unmapped_labels,
            dropped_labels=extraction.dropped_labels,
        )

    async def _load_source(
        self,
        config: PublicBenchmarkEvalConfig,
        aliases: AliasMapping,
        loaded: _LoadedSources,
    ) -> str:
        assert config.load_source is not None

        async def fetch(url: str) -> str | None:
            try:
                return await self._fetch_client.fetch_text(
                    url,
                    max_bytes=config.max_response_bytes,
                    timeout_seconds=config.timeout_seconds,
                )
            except BenchmarkSourceNotFoundError:
                return None

        key = (
            config.load_source,
            frozenset(
                alias.upstream_label
                for model_aliases in aliases.values()
                for alias in model_aliases
            ),
        )
        if key not in loaded:
            loaded[key] = await config.load_source(fetch, aliases)
        return loaded[key]


def _impute_task_costs(
    plans: Sequence[_BenchmarkSyncPlan],
) -> tuple[_BenchmarkSyncPlan, ...]:
    """Scale a model's published cost on a peer board using shared model rows.

    Only published, positive costs are anchors. Require two shared model/effort
    rows on the target and reference boards; never chain inferred estimates.
    A board without anchors stays unpriced.
    """
    completed: list[_BenchmarkSyncPlan] = []
    for plan in plans:
        target_costs = {
            _public_score_key(score): score.cost_per_task
            for score in plan.scores
            if score.cost_per_task is not None and score.cost_per_task > 0
        }
        scores: list[PublicBenchmarkResult] = []
        for score in plan.scores:
            if score.cost_per_task is not None:
                scores.append(score)
                continue
            estimates: list[float] = []
            for reference in plans:
                if (
                    reference.config.id == plan.config.id
                    or reference.config.source_id != plan.config.source_id
                ):
                    continue
                reference_costs = {
                    _public_score_key(row): row.cost_per_task
                    for row in reference.scores
                    if row.cost_per_task is not None and row.cost_per_task > 0
                }
                model_cost = reference_costs.get(_public_score_key(score))
                if model_cost is None:
                    continue
                ratios = [
                    target_cost / reference_costs[key]
                    for key, target_cost in target_costs.items()
                    if key in reference_costs
                ]
                if len(ratios) >= 2:
                    estimates.append(model_cost * median(ratios))
            if estimates:
                scores.append(
                    replace(
                        score,
                        cost_per_task=median(estimates),
                        cost_per_task_estimated=True,
                    )
                )
            else:
                scores.append(score)
        completed.append(replace(plan, scores=tuple(scores)))
    return tuple(completed)


def _validate_config(config: PublicBenchmarkEvalConfig) -> None:
    required_values = [
        config.id,
        config.name,
        config.description,
        config.source_id,
        config.source_name,
        config.source_url,
        config.harness,
    ]
    if any(not value.strip() for value in required_values):
        raise BenchmarkSyncError(
            f"Public benchmark config {config.id!r} has a blank required field."
        )
    if config.min_score >= config.max_score:
        raise BenchmarkSyncError(
            f"Public benchmark config {config.id!r} has an invalid score range."
        )
    if config.fetch_request is not None:
        method = config.fetch_request.method.upper()
        if method not in ("GET", "POST"):
            raise BenchmarkSyncError(
                f"Public benchmark config {config.id!r} uses unsupported "
                f"fetch method {method!r}; only GET and POST are allowed."
            )
        if not config.fetch_request.method.strip():
            raise BenchmarkSyncError(
                f"Public benchmark config {config.id!r} has a blank fetch method."
            )


def _safe_fetch_error_code(error: BenchmarkFetchError) -> str:
    if isinstance(error, BenchmarkSourceTooLargeError):
        return "source_too_large"
    return "fetch_failed"


async def _apply_sync_plan(
    session: AsyncSession, plan: _BenchmarkSyncPlan
) -> PublicBenchmarkSyncResult:
    await _upsert_eval(session, plan.config)
    inactive_count = await _upsert_scores(session, plan.config, plan.scores)
    return PublicBenchmarkSyncResult(
        eval_id=plan.config.id,
        score_count=len(plan.scores),
        inactive_score_count=inactive_count,
        skipped=False,
        unmapped_labels=plan.unmapped_labels,
        dropped_labels=plan.dropped_labels,
    )


async def _upsert_eval(
    session: AsyncSession, config: PublicBenchmarkEvalConfig
) -> None:
    now = datetime.now(tz=UTC)
    record = await session.get(Eval, config.id)
    if record is None:
        session.add(
            Eval(
                id=config.id,
                organization_id=None,
                name=config.name,
                description=config.description,
                min_score=config.min_score,
                max_score=config.max_score,
                created_by_user_id=None,
                created_at=now,
                updated_at=now,
                deleted_at=None,
            )
        )
        return
    record.organization_id = None
    record.name = config.name
    record.description = config.description
    record.min_score = config.min_score
    record.max_score = config.max_score
    record.created_by_user_id = None
    record.updated_at = now
    record.deleted_at = None


async def _soft_delete_public_benchmark_eval(
    session: AsyncSession, eval_id: str
) -> bool:
    record = await session.get(Eval, eval_id)
    if record is None or record.deleted_at is not None:
        return False
    if record.organization_id is not None:
        return False
    now = datetime.now(tz=UTC)
    record.deleted_at = now
    record.updated_at = now
    return True


async def _soft_delete_removed_public_benchmark_evals(
    session: AsyncSession, configured_eval_ids: set[str]
) -> tuple[str, ...]:
    result = await session.execute(
        select(Eval).where(
            Eval.organization_id.is_(None),
            Eval.deleted_at.is_(None),
            Eval.id.like("evl_public\\_%", escape="\\"),
        )
    )
    removed_eval_ids: list[str] = []
    now = datetime.now(tz=UTC)
    for record in result.scalars():
        if record.id in configured_eval_ids:
            continue
        record.deleted_at = now
        record.updated_at = now
        removed_eval_ids.append(record.id)
    return tuple(sorted(removed_eval_ids))


async def _upsert_scores(
    session: AsyncSession,
    config: PublicBenchmarkEvalConfig,
    scores: Sequence[PublicBenchmarkResult],
) -> int:
    now = datetime.now(tz=UTC)
    score_keys = [_public_score_key(score) for score in scores]
    if len(score_keys) != len(set(score_keys)):
        raise BenchmarkSyncError(
            f"Public benchmark {config.id!r} produced duplicate model/reasoning rows."
        )
    result = await session.execute(
        select(EvalScore).where(EvalScore.eval_id == config.id)
    )
    existing: dict[tuple[str, str], EvalScore] = {}
    duplicate_existing: list[EvalScore] = []
    for stored_score in sorted(result.scalars(), key=lambda item: item.row_index):
        key = _stored_public_score_key(stored_score)
        if key in existing:
            duplicate_existing.append(stored_score)
        else:
            existing[key] = stored_score
    active_keys = set(score_keys)
    ordered_scores = sorted(scores, key=_public_score_key)
    for row_index, score in enumerate(ordered_scores):
        metadata = {
            PUBLIC_BENCHMARK_METADATA_KEY: True,
            PUBLIC_BENCHMARK_SYNC_STATUS_KEY: PUBLIC_BENCHMARK_SYNC_STATUS_ACTIVE,
            "source_name": config.source_name,
            "source_url": config.source_url,
            "harness": config.harness,
            "source_row_name": score.row_name,
            "source_date": score.date,
            "last_synced_at": now.isoformat(),
        }
        if score.thinking_level is not None:
            metadata["thinking_level"] = score.thinking_level
        if score.cost_per_task is not None:
            metadata["cost_per_task_usd"] = score.cost_per_task
            metadata["cost_per_task_estimated"] = score.cost_per_task_estimated
        existing_score = existing.get(_public_score_key(score))
        if existing_score is None:
            session.add(
                EvalScore(
                    id=generate_prefixed_id("evr"),
                    eval_id=config.id,
                    row_index=row_index,
                    model_id=score.model_id,
                    score=score.score,
                    notes=_score_notes(score),
                    metadata_json=metadata,
                    created_at=now,
                )
            )
            continue
        existing_score.row_index = row_index
        existing_score.score = score.score
        existing_score.notes = _score_notes(score)
        existing_score.metadata_json = metadata

    inactive_count = 0
    for key, existing_score in existing.items():
        if key in active_keys:
            continue
        metadata = dict(existing_score.metadata_json)
        if metadata.get(PUBLIC_BENCHMARK_METADATA_KEY) is not True:
            continue
        metadata[PUBLIC_BENCHMARK_SYNC_STATUS_KEY] = (
            PUBLIC_BENCHMARK_SYNC_STATUS_INACTIVE
        )
        metadata["last_missing_upstream_at"] = now.isoformat()
        existing_score.metadata_json = metadata
        inactive_count += 1
    for duplicate in duplicate_existing:
        metadata = dict(duplicate.metadata_json)
        if metadata.get(PUBLIC_BENCHMARK_METADATA_KEY) is not True:
            continue
        metadata[PUBLIC_BENCHMARK_SYNC_STATUS_KEY] = (
            PUBLIC_BENCHMARK_SYNC_STATUS_INACTIVE
        )
        metadata["last_missing_upstream_at"] = now.isoformat()
        duplicate.metadata_json = metadata
        inactive_count += 1
    return inactive_count


def _public_score_key(score: PublicBenchmarkResult) -> tuple[str, str]:
    return (score.model_id, score.thinking_level or _UNSPECIFIED_THINKING_LEVEL_KEY)


def _stored_public_score_key(score: EvalScore) -> tuple[str, str]:
    thinking_level = score.metadata_json.get("thinking_level")
    return (
        score.model_id,
        thinking_level
        if isinstance(thinking_level, str)
        else _UNSPECIFIED_THINKING_LEVEL_KEY,
    )


def _score_notes(score: PublicBenchmarkResult) -> str:
    date_suffix = f", {score.date}" if score.date else ""
    return f"{score.row_name}{date_suffix}"
