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
