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
    scores_by_eval = await visible_eval_scores_by_eval(
        session,
        [eval_id],
        model_ids=model_ids,
    )
    return scores_by_eval[eval_id]


async def visible_eval_scores_by_eval(
    session: AsyncSession,
    eval_ids: Sequence[str],
    *,
    model_ids: Sequence[str] | None = None,
) -> dict[str, list[EvalScore]]:
    unique_eval_ids = tuple(dict.fromkeys(eval_ids))
    scores_by_eval: dict[str, list[EvalScore]] = {
        eval_id: [] for eval_id in unique_eval_ids
    }
    if not unique_eval_ids:
        return scores_by_eval
    if model_ids is not None and len(model_ids) == 0:
        return scores_by_eval
    statement = (
        select(EvalScore)
        .where(EvalScore.eval_id.in_(unique_eval_ids))
        .order_by(
            EvalScore.eval_id.asc(),
            EvalScore.row_index.asc(),
            EvalScore.id.asc(),
        )
    )
    if model_ids is not None:
        statement = statement.where(EvalScore.model_id.in_(model_ids))
    result = await session.execute(statement)
    for score in result.scalars():
        if is_active_public_benchmark_score(score.metadata_json):
            scores_by_eval[score.eval_id].append(score)
    return scores_by_eval


async def visible_eval_score_count(session: AsyncSession, eval_id: str) -> int:
    return len(await visible_eval_scores(session, eval_id))


async def visible_eval_score_metadata_by_eval(
    session: AsyncSession, eval_ids: Sequence[str]
) -> dict[str, list[tuple[str, float, dict[str, object]]]]:
    """Each visible score's (model_id, score, metadata_json), without full rows.

    Listing reads every score of every visible eval, so it must not pull the
    notes and timestamps of large org-owned scorecards.
    """
    scores_by_eval: dict[str, list[tuple[str, float, dict[str, object]]]] = {
        eval_id: [] for eval_id in eval_ids
    }
    if not eval_ids:
        return scores_by_eval
    result = await session.execute(
        select(
            EvalScore.eval_id,
            EvalScore.model_id,
            EvalScore.score,
            EvalScore.metadata_json,
        )
        .where(EvalScore.eval_id.in_(eval_ids))
        .order_by(
            EvalScore.eval_id.asc(),
            EvalScore.row_index.asc(),
            EvalScore.id.asc(),
        )
    )
    for eval_id, model_id, score, metadata_json in result:
        if is_active_public_benchmark_score(metadata_json):
            scores_by_eval[eval_id].append((model_id, score, metadata_json))
    return scores_by_eval
