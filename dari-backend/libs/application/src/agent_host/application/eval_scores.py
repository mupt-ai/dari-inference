"""Shared eval score visibility helpers."""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.db import EvalScore

from .public_benchmark_evals.metadata import is_active_public_benchmark_score


async def visible_eval_scores(
    session: AsyncSession,
    eval_id: str,
    *,
    model_ids: Sequence[str] | None = None,
) -> list[EvalScore]:
    if model_ids is not None and len(model_ids) == 0:
        return []
    statement = (
        select(EvalScore)
        .where(EvalScore.eval_id == eval_id)
        .order_by(EvalScore.row_index.asc(), EvalScore.id.asc())
    )
    if model_ids is not None:
        statement = statement.where(EvalScore.model_id.in_(model_ids))
    result = await session.execute(statement)
    return [
        score
        for score in result.scalars()
        if is_active_public_benchmark_score(score.metadata_json)
    ]


async def visible_eval_score_count(session: AsyncSession, eval_id: str) -> int:
    return len(await visible_eval_scores(session, eval_id))


async def visible_eval_score_counts(
    session: AsyncSession, eval_ids: Sequence[str]
) -> dict[str, int]:
    if not eval_ids:
        return {}
    counts = dict.fromkeys(eval_ids, 0)
    result = await session.execute(
        select(EvalScore.eval_id, EvalScore.metadata_json).where(
            EvalScore.eval_id.in_(eval_ids)
        )
    )
    for eval_id, metadata_json in result:
        if is_active_public_benchmark_score(metadata_json):
            counts[eval_id] += 1
    return counts
