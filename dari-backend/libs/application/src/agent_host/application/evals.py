"""Org-visible eval scorecard management."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import UTC, datetime
import math
from typing import Literal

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
)
from agent_host.contracts.helpers.strings import (
    normalize_optional_string,
    normalize_required_string,
)
from agent_host.db import Eval, EvalScore
from agent_host.domain import generate_prefixed_id

from .eval_scores import visible_eval_score_count, visible_eval_scores
from .errors import EvalNotFoundError
from .organizations import _require_admin_membership
from .public_benchmark_evals.benchmarks.registry import PUBLIC_BENCHMARK_EVALS

EvalVisibility = Literal["global", "organization"]
EvalSourceKind = Literal["dari_curated", "user_upload"]


@dataclass(frozen=True, slots=True)
class EvalScoreSummary:
    id: str
    row_index: int
    model_id: str
    score: float
    notes: str | None
    metadata_json: dict[str, object]
    created_at: datetime


@dataclass(frozen=True, slots=True)
class EvalSummary:
    id: str
    name: str
    description: str | None
    min_score: float
    max_score: float
    visibility: EvalVisibility
    source_kind: EvalSourceKind
    source_url: str | None
    organization_id: str | None
    created_by_user_id: str | None
    row_count: int
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None


@dataclass(frozen=True, slots=True)
class EvalDetail(EvalSummary):
    scores: tuple[EvalScoreSummary, ...]


class EvalService:
    async def list_evals(
        self,
        session: AsyncSession,
        organization_id: str,
        *,
        user_id: str,
    ) -> list[EvalSummary]:
        await _require_admin_membership(
            session, organization_id=organization_id, user_id=user_id
        )
        result = await session.execute(
            select(Eval)
            .where(
                Eval.deleted_at.is_(None),
                or_(
                    Eval.visibility == "global", Eval.organization_id == organization_id
                ),
            )
            .order_by(Eval.created_at.desc(), Eval.id.asc())
        )
        return [await self._summary(session, record) for record in result.scalars()]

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
            visibility="organization",
            source_kind="user_upload",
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
        existing_model_ids = await self._score_model_ids(session, record.id)
        duplicate_model_ids = sorted(
            existing_model_ids & {str(score["model_id"]) for score in normalized_scores}
        )
        if duplicate_model_ids:
            raise ValueError(
                f"An eval scorecard already contains a score for model_id {duplicate_model_ids[0]!r}."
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
                    Eval.visibility == "global", Eval.organization_id == organization_id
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
            Eval.visibility == "organization",
            Eval.deleted_at.is_(None),
        )
        if lock:
            statement = statement.with_for_update()
        result = await session.execute(statement)
        record = result.scalar_one_or_none()
        if record is None:
            raise EvalNotFoundError(f"Unknown eval {eval_id!r}.")
        return record

    async def _summary(self, session: AsyncSession, record: Eval) -> EvalSummary:
        return EvalSummary(
            id=record.id,
            name=record.name,
            description=record.description,
            min_score=record.min_score,
            max_score=record.max_score,
            visibility=_eval_visibility(record.visibility),
            source_kind=_eval_source_kind(record.source_kind),
            source_url=_public_benchmark_source_url(record.id),
            organization_id=record.organization_id,
            created_by_user_id=record.created_by_user_id,
            row_count=await self._score_count(session, record.id),
            created_at=record.created_at,
            updated_at=record.updated_at,
            deleted_at=record.deleted_at,
        )

    async def _detail(self, session: AsyncSession, record: Eval) -> EvalDetail:
        summary = await self._summary(session, record)
        return EvalDetail(
            **asdict(summary),
            scores=tuple(await self._scores(session, record.id)),
        )

    async def _score_count(self, session: AsyncSession, eval_id: str) -> int:
        return await visible_eval_score_count(session, eval_id)

    async def _score_model_ids(self, session: AsyncSession, eval_id: str) -> set[str]:
        result = await session.execute(
            select(EvalScore.model_id).where(EvalScore.eval_id == eval_id)
        )
        return {str(model_id) for model_id in result.scalars()}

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
            EvalScoreSummary(
                id=score.id,
                row_index=score.row_index,
                model_id=score.model_id,
                score=score.score,
                notes=score.notes,
                metadata_json=dict(score.metadata_json),
                created_at=score.created_at,
            )
            for score in await visible_eval_scores(session, eval_id)
        ]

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
    seen_model_ids: set[str] = set()
    for score in normalized:
        model_id = str(score["model_id"])
        if model_id in seen_model_ids:
            raise ValueError(f"Duplicate score row for model_id {model_id!r}.")
        seen_model_ids.add(model_id)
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
        metadata_json = raw_metadata_json
    else:
        raise ValueError("Eval score metadata_json must be an object.")
    return {
        "model_id": model_id,
        "score": normalized_score,
        "notes": normalize_optional_string(
            value.get("notes"),
            label="Eval score notes",
            max_chars=EVAL_SCORE_NOTES_MAX_CHARS,
        ),
        "metadata_json": dict(metadata_json),
    }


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
        "metadata_json": getattr(value, "metadata_json", None),
    }


def _eval_visibility(value: str) -> EvalVisibility:
    if value == "global":
        return "global"
    return "organization"


def _eval_source_kind(value: str) -> EvalSourceKind:
    if value == "dari_curated":
        return "dari_curated"
    return "user_upload"


def _public_benchmark_source_url(eval_id: str) -> str | None:
    config = PUBLIC_BENCHMARK_EVALS.get(eval_id)
    if config is None:
        return None
    return config.source_url
