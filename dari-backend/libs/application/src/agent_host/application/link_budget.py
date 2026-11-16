"""A Dari Link grant's budget: the most tokens its app may use in each rolling
window, across all of the grant's plans and API keys together. Mirrors the
gateway's ``runtime/link_budget.ts``.

A grant's tokens are what Dari recorded for its requests in ``link_usage``
(child tokens included): input + output + cache read + cache write, the same
total the Connected Apps page shows. A window's used tokens are those of
requests received in its last ``window_minutes``. Each request is checked
before it is served, so one in flight may take a window past its cap.

A window at its cap is back once enough of its oldest requests roll off to
bring it under the cap again: its ``resets_at`` is when that happens.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.contracts.helpers.datetimes import normalize_utc
from agent_host.db import LinkUsage

# The windows a budget can cap: five hours and one week.
WINDOW_MINUTES = (300, 10080)

_TOKENS = (
    LinkUsage.input_tokens
    + LinkUsage.output_tokens
    + LinkUsage.cache_read_tokens
    + LinkUsage.cache_write_tokens
)


@dataclass(frozen=True, slots=True)
class BudgetStanding:
    window_minutes: int
    max_tokens: int
    used_tokens: int
    # At the cap: when enough of the window rolls off to be under it; else None.
    resets_at: datetime | None


def parse_budget(value: list[dict[str, int]] | None) -> list[tuple[int, int]]:
    """``(window_minutes, max_tokens)`` of a stored budget, shortest window first.

    An entry without ``max_tokens`` (a share-of-plan limit from before token
    caps) is no limit.
    """
    return sorted(
        (int(entry["window_minutes"]), int(entry["max_tokens"]))
        for entry in value or []
        if "max_tokens" in entry
    )


def budget_json(budget: list[tuple[int, int]]) -> list[dict[str, int]] | None:
    return [
        {"window_minutes": minutes, "max_tokens": tokens}
        for minutes, tokens in sorted(budget)
    ] or None


def valid_budget(entries: list[tuple[int, int]]) -> bool:
    minutes = [m for m, _ in entries]
    return len(set(minutes)) == len(minutes) and all(
        m in WINDOW_MINUTES and tokens > 0 for m, tokens in entries
    )


async def link_budget_standings(
    session: AsyncSession,
    *,
    grant_id: str,
    budget: list[dict[str, int]] | None,
    now: datetime,
) -> list[BudgetStanding]:
    """Each of the grant's budget windows as it stands now."""
    standings: list[BudgetStanding] = []
    for minutes, max_tokens in parse_budget(budget):
        in_window = (
            LinkUsage.grant_id == grant_id,
            LinkUsage.received_at > now - timedelta(minutes=minutes),
        )
        used = int(
            await session.scalar(
                select(func.coalesce(func.sum(_TOKENS), 0)).where(*in_window)
            )
            or 0
        )
        resets_at = None
        if used >= max_tokens:
            # The newest request that, with every request after it, reaches
            # the cap: once it rolls off, the window is under the cap.
            newer = (
                select(
                    LinkUsage.received_at,
                    func.sum(_TOKENS)
                    .over(
                        order_by=(
                            LinkUsage.received_at.desc(),
                            LinkUsage.routing_request_id.desc(),
                        )
                    )
                    .label("newer"),
                )
                .where(*in_window)
                .subquery()
            )
            last_needed = await session.scalar(
                select(newer.c.received_at)
                .where(newer.c.newer >= max_tokens)
                .order_by(newer.c.received_at.desc())
                .limit(1)
            )
            if last_needed is not None:
                resets_at = normalize_utc(last_needed) + timedelta(minutes=minutes)
        standings.append(
            BudgetStanding(
                window_minutes=minutes,
                max_tokens=max_tokens,
                used_tokens=used,
                resets_at=resets_at,
            )
        )
    return standings


def over_budget_until(standings: list[BudgetStanding]) -> datetime | None:
    """None while the grant is within its budget; otherwise when it is back."""
    return max(
        (s.resets_at for s in standings if s.resets_at is not None), default=None
    )
