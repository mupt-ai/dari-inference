"""Org-visible eval scorecard management."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, fields
from datetime import UTC, datetime
from functools import lru_cache
import math
import time

from sqlalchemy import delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.contracts import (
    EVAL_DEFAULT_MAX_SCORE,
    EVAL_DEFAULT_MIN_SCORE,
    EVAL_DESCRIPTION_MAX_CHARS,
    EVAL_NAME_MAX_CHARS,
    EVAL_SCORE_MODEL_ID_MAX_CHARS,
    EVAL_SCORE_NOTES_MAX_CHARS,
    EVAL_SCORE_ROWS_MAX_COUNT,
    REASONING_EFFORT_VALUES,
)
from agent_host.contracts.helpers.strings import (
    normalize_optional_string,
    normalize_required_string,
)
from agent_host.db import Eval, EvalScore
from agent_host.domain import generate_prefixed_id

from .eval_scores import (
    visible_eval_score_count,
    visible_eval_score_metadata_by_eval,
    visible_eval_scores,
)
from .errors import EvalNotFoundError
from .organizations import _require_admin_membership
from .public_benchmark_evals.metadata import (
    PUBLIC_BENCHMARK_METADATA_KEY,
    is_active_public_benchmark_score,
)
from .routing_model_catalog import (
    RouterModelExecutionConfig,
    built_in_router_model_catalog_entries,
    normalize_router_model_thinking_level,
    router_model_thinking_level_alias_rank,
)


@dataclass(frozen=True, slots=True)
class EvalScoreSummary:
    id: str
    row_index: int
    model_id: str
    score: float
    notes: str | None
    thinking_level: str | None
    metadata_json: dict[str, object]
    created_at: datetime


@dataclass(frozen=True, slots=True)
class EvalModelSummary:
    model_id: str
    thinking_levels: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class EvalPick:
    """A standout score: the best score, the lowest cost per task, or both."""

    model_id: str
    thinking_level: str | None
    score: float
    cost_per_task_usd: float | None
    roles: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _ScorePoint:
    model_id: str
    thinking_level: str | None
    score: float
    cost_per_task_usd: float | None


@dataclass(frozen=True, slots=True)
class EvalModelFilter:
    """One selected model; empty thinking_levels matches any level."""

    model_id: str
    thinking_levels: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class EvalSummary:
    id: str
    name: str
    description: str | None
    min_score: float
    max_score: float
    source_name: str | None
    source_url: str | None
    organization_id: str | None
    created_by_user_id: str | None
    row_count: int
    models: tuple[EvalModelSummary, ...]
    picks: tuple[EvalPick, ...]
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None


@dataclass(frozen=True, slots=True)
class EvalDetail(EvalSummary):
    scores: tuple[EvalScoreSummary, ...]


@dataclass(frozen=True, slots=True)
class PublicEvalCatalogScore:
    model_id: str
    score: float
    notes: str | None
    thinking_level: str | None
    source_row_name: str | None
    source_date: str | None
    last_synced_at: str | None
    sample_count: int | None
    cost_per_task_usd: float | None


@dataclass(frozen=True, slots=True)
class PublicEvalCatalogCard:
    id: str
    name: str
    description: str
    min_score: float
    max_score: float
    source_id: str
    source_name: str
    source_url: str
    harness: str
    updated_at: datetime | None
    scores: tuple[PublicEvalCatalogScore, ...]


@dataclass(frozen=True)
class _PublicCatalogScoreRow:
    model_id: str
    score: float
    notes: str | None
    metadata_json: dict[str, object]


@dataclass(frozen=True)
class _PublicCatalogSource:
    source_id: str
    source_name: str
    source_url: str
    harness: str


# Plain values, not ORM rows: the cache outlives the session that read them.
@dataclass(frozen=True)
class _PublicCatalogEval:
    id: str
    name: str
    description: str | None
    min_score: float
    max_score: float
    updated_at: datetime
    source: _PublicCatalogSource | None


@dataclass(frozen=True)
class _PublicCatalogRows:
    evals: tuple[_PublicCatalogEval, ...]
    scores: Mapping[str, Sequence[_PublicCatalogScoreRow]]


_PUBLIC_CATALOG_REFRESH_SECONDS = 60.0


class EvalService:
    def __init__(self) -> None:
        self._public_catalog: tuple[float, _PublicCatalogRows] | None = None

    async def list_evals(
        self,
        session: AsyncSession,
        organization_id: str,
        *,
        user_id: str,
        model_filters: Sequence[EvalModelFilter] = (),
    ) -> list[EvalSummary]:
        await _require_admin_membership(
            session, organization_id=organization_id, user_id=user_id
        )
        result = await session.execute(
            select(Eval)
            .where(
                Eval.deleted_at.is_(None),
                or_(
                    Eval.organization_id.is_(None),
                    Eval.organization_id == organization_id,
                ),
            )
            .order_by(Eval.created_at.desc(), Eval.id.asc())
        )
        records = list(result.scalars())
        scores_by_eval = await visible_eval_score_metadata_by_eval(
            session, [record.id for record in records]
        )
        summaries = [
            self._summary(
                record,
                points=[
                    _ScorePoint(
                        model_id=model_id,
                        thinking_level=_metadata_thinking_level(metadata_json),
                        score=score,
                        cost_per_task_usd=_metadata_cost_per_task(metadata_json),
                    )
                    for model_id, score, metadata_json in scores_by_eval[record.id]
                ],
                source=_public_catalog_source(
                    metadata_json for _, _, metadata_json in scores_by_eval[record.id]
                ),
            )
            for record in records
        ]
        return [
            summary
            for summary in summaries
            if _eval_matches_model_filters(summary.models, model_filters)
        ]

    async def get_eval(
        self,
        session: AsyncSession,
        organization_id: str,
        eval_id: str,
        *,
        user_id: str,
    ) -> EvalDetail:
        await _require_admin_membership(
            session, organization_id=organization_id, user_id=user_id
        )
        record = await self._get_visible_eval(session, organization_id, eval_id)
        return await self._detail(session, record)

    async def resolve_public_catalog(
        self,
        session: AsyncSession,
        *,
        model_configs: Mapping[str, RouterModelExecutionConfig],
    ) -> tuple[PublicEvalCatalogCard, ...]:
        rows = await self._public_catalog_rows(session)
        return tuple(
            PublicEvalCatalogCard(
                id=record.id,
                name=record.name,
                description=record.description or "",
                min_score=record.min_score,
                max_score=record.max_score,
                source_id=record.source.source_id,
                source_name=record.source.source_name,
                source_url=record.source.source_url,
                harness=record.source.harness,
                updated_at=record.updated_at,
                scores=_public_catalog_scores(
                    rows.scores.get(record.id, ()),
                    model_configs=model_configs,
                ),
            )
            for record in rows.evals
            if record.source is not None
        )

    async def _public_catalog_rows(self, session: AsyncSession) -> _PublicCatalogRows:
        """Public eval scores, shared by every router and reread once a minute.

        Every routed request resolves this catalog, and it only changes when the
        benchmark sync writes public rows.
        """
        cached = self._public_catalog
        if (
            cached is not None
            and time.monotonic() - cached[0] < _PUBLIC_CATALOG_REFRESH_SECONDS
        ):
            return cached[1]
        result = await session.execute(
            select(Eval)
            .where(
                Eval.organization_id.is_(None),
                Eval.deleted_at.is_(None),
                Eval.id.like("evl_public\\_%", escape="\\"),
            )
            .order_by(Eval.id.asc())
        )
        records = list(result.scalars())
        scores: dict[str, list[_PublicCatalogScoreRow]] = {}
        sources: dict[str, _PublicCatalogSource] = {}
        if records:
            # Imputation ratios are learned across models, including models that
            # are not candidates on this router. Restricting this catalog to the
            # enabled models can remove the only observations connecting two
            # thinking levels (for example xhigh and max). Inactive rows still
            # carry the source a card is labelled with, so they are read too.
            score_result = await session.execute(
                select(
                    EvalScore.eval_id,
                    EvalScore.model_id,
                    EvalScore.score,
                    EvalScore.notes,
                    EvalScore.metadata_json,
                )
                .where(EvalScore.eval_id.in_(tuple(record.id for record in records)))
                .order_by(
                    EvalScore.eval_id.asc(),
                    EvalScore.row_index.asc(),
                    EvalScore.id.asc(),
                )
            )
            for eval_id, model_id, score, notes, metadata_json in score_result:
                if metadata_json.get(PUBLIC_BENCHMARK_METADATA_KEY) is not True:
                    continue
                if eval_id not in sources:
                    source = _public_catalog_source([metadata_json])
                    if source is not None:
                        sources[eval_id] = source
                if is_active_public_benchmark_score(metadata_json):
                    scores.setdefault(eval_id, []).append(
                        _PublicCatalogScoreRow(
                            model_id=model_id,
                            score=score,
                            notes=notes,
                            metadata_json=metadata_json,
                        )
                    )
        evals = tuple(
            _PublicCatalogEval(
                id=record.id,
                name=record.name,
                description=record.description,
                min_score=record.min_score,
                max_score=record.max_score,
                updated_at=record.updated_at,
                source=sources.get(record.id),
            )
            for record in records
        )
        rows = _PublicCatalogRows(evals=evals, scores=scores)
        self._public_catalog = (time.monotonic(), rows)
        return rows

    async def create_eval(
        self,
        session: AsyncSession,
        organization_id: str,
        *,
        user_id: str,
        name: str,
        description: str | None,
        min_score: float = EVAL_DEFAULT_MIN_SCORE,
        max_score: float = EVAL_DEFAULT_MAX_SCORE,
        scores: list[object] | None = None,
    ) -> EvalDetail:
        await _require_admin_membership(
            session, organization_id=organization_id, user_id=user_id
        )
        score_range = _normalize_score_range(min_score, max_score)
        normalized_scores = _normalize_score_rows(scores or [], score_range=score_range)
        now = datetime.now(tz=UTC)
        record = Eval(
            id=generate_prefixed_id("evl"),
            organization_id=organization_id,
            name=normalize_required_string(
                name, label="Eval name", max_chars=EVAL_NAME_MAX_CHARS
            ),
            description=normalize_optional_string(
                description,
                label="Eval description",
                max_chars=EVAL_DESCRIPTION_MAX_CHARS,
            ),
            min_score=score_range[0],
            max_score=score_range[1],
            created_by_user_id=user_id,
            created_at=now,
            updated_at=now,
            deleted_at=None,
        )
        session.add(record)
        self._add_scores(
            session,
            record.id,
            normalized_scores,
            start_index=0,
            created_at=now,
        )
        await session.commit()
        return await self._detail(session, record)

    async def update_eval(
        self,
        session: AsyncSession,
        organization_id: str,
        eval_id: str,
        *,
        user_id: str,
        name: str,
        description: str | None,
        min_score: float,
        max_score: float,
    ) -> EvalDetail:
        await _require_admin_membership(
            session, organization_id=organization_id, user_id=user_id
        )
        record = await self._get_mutable_eval(session, organization_id, eval_id)
        record.name = normalize_required_string(
            name, label="Eval name", max_chars=EVAL_NAME_MAX_CHARS
        )
        record.description = normalize_optional_string(
            description,
            label="Eval description",
            max_chars=EVAL_DESCRIPTION_MAX_CHARS,
        )
        score_range = _normalize_score_range(min_score, max_score)
        await self._ensure_existing_scores_in_range(session, record.id, score_range)
        record.min_score = score_range[0]
        record.max_score = score_range[1]
        record.updated_at = datetime.now(tz=UTC)
        await session.commit()
        return await self._detail(session, record)

    async def delete_eval(
        self,
        session: AsyncSession,
        organization_id: str,
        eval_id: str,
        *,
        user_id: str,
    ) -> EvalDetail:
        await _require_admin_membership(
            session, organization_id=organization_id, user_id=user_id
        )
        record = await self._get_mutable_eval(session, organization_id, eval_id)
        record.deleted_at = datetime.now(tz=UTC)
        record.updated_at = record.deleted_at
        await session.commit()
        return await self._detail(session, record)

    async def replace_scores(
        self,
        session: AsyncSession,
        organization_id: str,
        eval_id: str,
        *,
        user_id: str,
        scores: list[object],
    ) -> EvalDetail:
        await _require_admin_membership(
            session, organization_id=organization_id, user_id=user_id
        )
        record = await self._get_mutable_eval(
            session, organization_id, eval_id, lock=True
        )
        normalized_scores = _normalize_score_rows(
            scores, score_range=(record.min_score, record.max_score)
        )
        # Serialize score rewrites with appends so row indexes and caps are
        # computed against a stable score set for this eval.
        await session.execute(delete(EvalScore).where(EvalScore.eval_id == eval_id))
        now = datetime.now(tz=UTC)
        self._add_scores(
            session,
            record.id,
            normalized_scores,
            start_index=0,
            created_at=now,
        )
        record.updated_at = now
        await session.commit()
        return await self._detail(session, record)

    async def append_scores(
        self,
        session: AsyncSession,
        organization_id: str,
        eval_id: str,
        *,
        user_id: str,
        scores: list[object],
    ) -> EvalDetail:
        await _require_admin_membership(
            session, organization_id=organization_id, user_id=user_id
        )
        record = await self._get_mutable_eval(
            session, organization_id, eval_id, lock=True
        )
        normalized_scores = _normalize_score_rows(
            scores, score_range=(record.min_score, record.max_score)
        )
        # Serialize append requests for one eval so the row-cap count and next
        # row indexes are computed from the latest committed score set.
        current_count = await self._score_count(session, record.id)
        if current_count + len(normalized_scores) > EVAL_SCORE_ROWS_MAX_COUNT:
            raise ValueError(
                f"An eval can contain at most {EVAL_SCORE_ROWS_MAX_COUNT} score rows."
            )
        existing_score_keys = await self._score_keys(session, record.id)
        duplicate_score_keys = sorted(
            existing_score_keys
            & {
                (str(score["model_id"]), _score_thinking_level(score))
                for score in normalized_scores
            }
        )
        if duplicate_score_keys:
            model_id, thinking_level = duplicate_score_keys[0]
            suffix = (
                ""
                if thinking_level is None
                else f" at thinking_level {thinking_level!r}"
            )
            raise ValueError(
                f"An eval scorecard already contains a score for model_id {model_id!r}{suffix}."
            )
        now = datetime.now(tz=UTC)
        self._add_scores(
            session,
            record.id,
            normalized_scores,
            start_index=await self._next_score_index(session, record.id),
            created_at=now,
        )
        record.updated_at = now
        await session.commit()
        return await self._detail(session, record)

    async def _get_visible_eval(
        self, session: AsyncSession, organization_id: str, eval_id: str
    ) -> Eval:
        result = await session.execute(
            select(Eval).where(
                Eval.id == eval_id,
                Eval.deleted_at.is_(None),
                or_(
                    Eval.organization_id.is_(None),
                    Eval.organization_id == organization_id,
                ),
            )
        )
        record = result.scalar_one_or_none()
        if record is None:
            raise EvalNotFoundError(f"Unknown eval {eval_id!r}.")
        return record

    async def _get_mutable_eval(
        self,
        session: AsyncSession,
        organization_id: str,
        eval_id: str,
        *,
        lock: bool = False,
    ) -> Eval:
        statement = select(Eval).where(
            Eval.id == eval_id,
            Eval.organization_id == organization_id,
            Eval.deleted_at.is_(None),
        )
        if lock:
            statement = statement.with_for_update()
        result = await session.execute(statement)
        record = result.scalar_one_or_none()
        if record is None:
            raise EvalNotFoundError(f"Unknown eval {eval_id!r}.")
        return record

    def _summary(
        self,
        record: Eval,
        *,
        points: Sequence[_ScorePoint],
        source: _PublicCatalogSource | None = None,
    ) -> EvalSummary:
        # Deprecated models keep their scores but, as in the model catalog, are
        # not listed as scored models or picked.
        current = [
            point for point in points if point.model_id not in _deprecated_model_ids()
        ]
        return EvalSummary(
            id=record.id,
            name=record.name,
            description=record.description,
            min_score=record.min_score,
            max_score=record.max_score,
            source_name=source.source_name if source is not None else None,
            source_url=source.source_url if source is not None else None,
            organization_id=record.organization_id,
            created_by_user_id=record.created_by_user_id,
            row_count=len(points),
            models=_eval_model_summaries(current),
            picks=_eval_picks(current),
            created_at=record.created_at,
            updated_at=record.updated_at,
            deleted_at=record.deleted_at,
        )

    async def _detail(self, session: AsyncSession, record: Eval) -> EvalDetail:
        scores = tuple(await self._scores(session, record.id))
        return _eval_detail(
            self._summary(
                record,
                points=_score_points(scores),
                source=_public_catalog_source(score.metadata_json for score in scores),
            ),
            scores,
        )

    async def _score_count(self, session: AsyncSession, eval_id: str) -> int:
        return await visible_eval_score_count(session, eval_id)

    async def _score_keys(
        self, session: AsyncSession, eval_id: str
    ) -> set[tuple[str, str | None]]:
        result = await session.execute(
            select(EvalScore).where(EvalScore.eval_id == eval_id)
        )
        return {
            (score.model_id, _metadata_thinking_level(score.metadata_json))
            for score in result.scalars()
        }

    async def _ensure_existing_scores_in_range(
        self, session: AsyncSession, eval_id: str, score_range: tuple[float, float]
    ) -> None:
        min_score, max_score = score_range
        result = await session.execute(
            select(func.count())
            .select_from(EvalScore)
            .where(
                EvalScore.eval_id == eval_id,
                or_(EvalScore.score < min_score, EvalScore.score > max_score),
            )
        )
        if int(result.scalar_one()) > 0:
            raise ValueError(
                "Existing eval scores must fall within the requested score range."
            )

    async def _scores(
        self, session: AsyncSession, eval_id: str
    ) -> list[EvalScoreSummary]:
        return [
            self._score_summary(score)
            for score in await visible_eval_scores(session, eval_id)
        ]

    def _score_summary(self, score: EvalScore) -> EvalScoreSummary:
        return _eval_score_summary(
            score,
            thinking_level=_metadata_thinking_level(score.metadata_json),
        )

    async def _next_score_index(self, session: AsyncSession, eval_id: str) -> int:
        result = await session.execute(
            select(func.max(EvalScore.row_index)).where(EvalScore.eval_id == eval_id)
        )
        max_index = result.scalar_one_or_none()
        return 0 if max_index is None else int(max_index) + 1

    def _add_scores(
        self,
        session: AsyncSession,
        eval_id: str,
        scores: list[dict[str, object]],
        *,
        start_index: int,
        created_at: datetime,
    ) -> None:
        for offset, score in enumerate(scores):
            metadata_json = score["metadata_json"]
            session.add(
                EvalScore(
                    id=generate_prefixed_id("evr"),
                    eval_id=eval_id,
                    row_index=start_index + offset,
                    model_id=str(score["model_id"]),
                    score=float(score["score"]),
                    notes=score["notes"] if isinstance(score["notes"], str) else None,
                    metadata_json=dict(metadata_json)
                    if isinstance(metadata_json, dict)
                    else {},
                    created_at=created_at,
                )
            )


def _eval_detail(
    summary: EvalSummary, scores: tuple[EvalScoreSummary, ...]
) -> EvalDetail:
    # Not asdict(): it would recurse into the nested model summaries.
    return EvalDetail(
        **{field.name: getattr(summary, field.name) for field in fields(summary)},
        scores=scores,
    )


def _score_points(scores: Sequence[EvalScoreSummary]) -> list[_ScorePoint]:
    return [
        _ScorePoint(
            model_id=score.model_id,
            thinking_level=score.thinking_level,
            score=score.score,
            cost_per_task_usd=_metadata_cost_per_task(score.metadata_json),
        )
        for score in scores
    ]


def _eval_model_summaries(
    points: Sequence[_ScorePoint],
) -> tuple[EvalModelSummary, ...]:
    levels_by_model: dict[str, set[str]] = {}
    for point in points:
        levels = levels_by_model.setdefault(point.model_id, set())
        if point.thinking_level is not None:
            levels.add(point.thinking_level)
    return tuple(
        EvalModelSummary(
            model_id=model_id,
            thinking_levels=tuple(
                level for level in REASONING_EFFORT_VALUES if level in levels
            ),
        )
        for model_id, levels in levels_by_model.items()
    )


@lru_cache(maxsize=1)
def _deprecated_model_ids() -> frozenset[str]:
    return frozenset(
        entry.id
        for entry in built_in_router_model_catalog_entries()
        if entry.deprecated
    )


def _eval_picks(points: Sequence[_ScorePoint]) -> tuple[EvalPick, ...]:
    """The cheapest priced score and the best score; one pick when they match.

    Ties on score go to the cheaper row, and ties on cost to the better score.
    """
    if not points:
        return ()
    best = max(
        points,
        key=lambda point: (
            point.score,
            -(
                point.cost_per_task_usd
                if point.cost_per_task_usd is not None
                else math.inf
            ),
        ),
    )
    priced = [point for point in points if point.cost_per_task_usd is not None]
    cheapest = (
        min(priced, key=lambda point: (point.cost_per_task_usd, -point.score))
        if priced
        else None
    )
    if cheapest is None:
        return (_eval_pick(best, ("best_score",)),)
    if cheapest is best:
        return (_eval_pick(best, ("lowest_cost", "best_score")),)
    return (_eval_pick(cheapest, ("lowest_cost",)), _eval_pick(best, ("best_score",)))


def _eval_pick(point: _ScorePoint, roles: tuple[str, ...]) -> EvalPick:
    return EvalPick(
        model_id=point.model_id,
        thinking_level=point.thinking_level,
        score=point.score,
        cost_per_task_usd=point.cost_per_task_usd,
        roles=roles,
    )


def _eval_matches_model_filters(
    models: Sequence[EvalModelSummary],
    model_filters: Sequence[EvalModelFilter],
) -> bool:
    """Every selected model must be scored, at any of its selected levels."""
    levels_by_model = {model.model_id: model.thinking_levels for model in models}
    for model_filter in model_filters:
        levels = levels_by_model.get(model_filter.model_id)
        if levels is None:
            return False
        if model_filter.thinking_levels and not set(levels).intersection(
            model_filter.thinking_levels
        ):
            return False
    return True


def _eval_score_summary(
    score: EvalScore,
    *,
    thinking_level: str | None,
) -> EvalScoreSummary:
    return EvalScoreSummary(
        id=score.id,
        row_index=score.row_index,
        model_id=score.model_id,
        score=score.score,
        notes=score.notes,
        thinking_level=thinking_level,
        metadata_json=dict(score.metadata_json),
        created_at=score.created_at,
    )


def _public_catalog_scores(
    scores: Sequence[_PublicCatalogScoreRow],
    *,
    model_configs: Mapping[str, RouterModelExecutionConfig],
) -> tuple[PublicEvalCatalogScore, ...]:
    resolved: dict[
        tuple[str, str | None],
        tuple[tuple[int, int], PublicEvalCatalogScore],
    ] = {}
    for score in scores:
        source_level = _metadata_thinking_level(score.metadata_json)
        thinking_level = normalize_router_model_thinking_level(
            source_level,
            model_id=score.model_id,
            model_configs=model_configs,
        )
        key = (score.model_id, thinking_level)
        rank = router_model_thinking_level_alias_rank(
            source_level,
            normalized_level=thinking_level,
        )
        existing = resolved.get(key)
        if existing is not None and existing[0] <= rank:
            continue
        resolved[key] = (rank, _public_catalog_score(score, thinking_level))
    return tuple(score for _, score in resolved.values())


def _public_catalog_score(
    score: _PublicCatalogScoreRow,
    thinking_level: str | None,
) -> PublicEvalCatalogScore:
    metadata_json = score.metadata_json
    return PublicEvalCatalogScore(
        model_id=score.model_id,
        score=score.score,
        notes=score.notes,
        thinking_level=thinking_level,
        source_row_name=_metadata_string(metadata_json, "source_row_name"),
        source_date=_metadata_string(metadata_json, "source_date"),
        last_synced_at=_metadata_string(metadata_json, "last_synced_at"),
        sample_count=_metadata_positive_int(metadata_json, "sample_count"),
        cost_per_task_usd=_metadata_cost_per_task(metadata_json),
    )


def _metadata_string(metadata_json: object, key: str) -> str | None:
    if not isinstance(metadata_json, dict):
        return None
    value = metadata_json.get(key)
    return value if isinstance(value, str) else None


def _metadata_cost_per_task(metadata_json: object) -> float | None:
    if not isinstance(metadata_json, dict):
        return None
    value = metadata_json.get("cost_per_task_usd")
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if math.isfinite(value) and value >= 0 else None


def _metadata_positive_int(metadata_json: object, key: str) -> int | None:
    if not isinstance(metadata_json, dict):
        return None
    value = metadata_json.get(key)
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        return None
    return value


def _normalize_score_rows(
    scores: list[object], *, score_range: tuple[float, float]
) -> list[dict[str, object]]:
    if len(scores) > EVAL_SCORE_ROWS_MAX_COUNT:
        raise ValueError(
            f"An eval can contain at most {EVAL_SCORE_ROWS_MAX_COUNT} score rows."
        )
    normalized = [
        _normalize_score_row(score, score_range=score_range) for score in scores
    ]
    seen_score_keys: set[tuple[str, str | None]] = set()
    for score in normalized:
        model_id = str(score["model_id"])
        thinking_level = _score_thinking_level(score)
        key = (model_id, thinking_level)
        if key in seen_score_keys:
            suffix = (
                ""
                if thinking_level is None
                else f" at thinking_level {thinking_level!r}"
            )
            raise ValueError(f"Duplicate score row for model_id {model_id!r}{suffix}.")
        seen_score_keys.add(key)
    return normalized


def _normalize_score_row(
    value: object, *, score_range: tuple[float, float]
) -> dict[str, object]:
    if not isinstance(value, dict):
        value = _object_attributes(value)
    model_id = normalize_required_string(
        value.get("model_id"),
        label="Model id",
        max_chars=EVAL_SCORE_MODEL_ID_MAX_CHARS,
    )
    score = value.get("score")
    if (
        isinstance(score, bool)
        or not isinstance(score, int | float)
        or not math.isfinite(score)
    ):
        raise ValueError("Eval score must be a finite number.")
    normalized_score = float(score)
    min_score, max_score = score_range
    if normalized_score < min_score or normalized_score > max_score:
        raise ValueError(
            f"Eval score for model_id {model_id!r} must be between {min_score} and {max_score}."
        )
    raw_metadata_json = value.get("metadata_json")
    if raw_metadata_json is None:
        metadata_json: dict[str, object] = {}
    elif isinstance(raw_metadata_json, dict):
        metadata_json = dict(raw_metadata_json)
    else:
        raise ValueError("Eval score metadata_json must be an object.")
    thinking_level = _normalize_thinking_level(
        value.get("thinking_level", metadata_json.get("thinking_level")),
        label=f"Eval score thinking_level for model_id {model_id!r}",
    )
    if thinking_level is None:
        metadata_json.pop("thinking_level", None)
    else:
        metadata_json["thinking_level"] = thinking_level
    return {
        "model_id": model_id,
        "score": normalized_score,
        "notes": normalize_optional_string(
            value.get("notes"),
            label="Eval score notes",
            max_chars=EVAL_SCORE_NOTES_MAX_CHARS,
        ),
        "thinking_level": thinking_level,
        "metadata_json": metadata_json,
    }


def _score_thinking_level(score: dict[str, object]) -> str | None:
    value = score.get("thinking_level")
    return value if isinstance(value, str) else None


def _metadata_thinking_level(metadata_json: object) -> str | None:
    if not isinstance(metadata_json, dict):
        return None
    try:
        return _normalize_thinking_level(
            metadata_json.get("thinking_level"), label="thinking_level"
        )
    except ValueError:
        return None


def _normalize_thinking_level(value: object, *, label: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{label} must be a string.")
    normalized = value.strip().lower()
    if not normalized:
        return None
    if normalized not in REASONING_EFFORT_VALUES:
        supported = ", ".join(REASONING_EFFORT_VALUES)
        raise ValueError(f"{label} must be one of: {supported}.")
    return normalized


def _normalize_score_range(min_score: object, max_score: object) -> tuple[float, float]:
    if (
        isinstance(min_score, bool)
        or isinstance(max_score, bool)
        or not isinstance(min_score, int | float)
        or not isinstance(max_score, int | float)
        or not math.isfinite(min_score)
        or not math.isfinite(max_score)
    ):
        raise ValueError("Eval score range values must be finite numbers.")
    normalized_min = float(min_score)
    normalized_max = float(max_score)
    if normalized_min >= normalized_max:
        raise ValueError("Eval min_score must be less than max_score.")
    return normalized_min, normalized_max


def _object_attributes(value: object) -> dict[str, object]:
    return {
        "model_id": getattr(value, "model_id", None),
        "score": getattr(value, "score", None),
        "notes": getattr(value, "notes", None),
        "thinking_level": getattr(value, "thinking_level", None),
        "metadata_json": getattr(value, "metadata_json", None),
    }


def _public_catalog_source(
    metadata_items: Iterable[Mapping[str, object]],
) -> _PublicCatalogSource | None:
    """The source the benchmark sync stamped on a public eval's score rows."""
    for metadata in metadata_items:
        if metadata.get(PUBLIC_BENCHMARK_METADATA_KEY) is not True:
            continue
        values = [
            _metadata_string(metadata, key)
            for key in ("source_id", "source_name", "source_url", "harness")
        ]
        if all(values):
            return _PublicCatalogSource(*values)
    return None
