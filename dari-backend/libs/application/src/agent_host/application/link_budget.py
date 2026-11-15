"""A Dari Link grant's budget: the most of each quota window of a granted plan
its app may use, as a share of the window. One budget applies to each granted
plan on its own. Mirrors the gateway's ``runtime/link_budget.ts``.

Use is measured from the plan's own reports. Every response a plan serves
reports each window's utilization; when the grant's request made the report,
the rise since the plan's previous report of that window is the grant's:

- same window (its reset moved by less than ``SAME_WINDOW``): the rise, never
  below zero;
- the window reset since the previous report: everything used in the new
  window;
- no previous report of that window: nothing, as there is no baseline yet.

The rise also holds whatever else used the plan between the two reports, so a
grant is charged at least what it used, possibly more.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.contracts.helpers.datetimes import normalize_utc
from agent_host.db import LinkBudgetUse

SAME_WINDOW = timedelta(minutes=10)


@dataclass(frozen=True, slots=True)
class BudgetWindow:
    minutes: int
    utilization: float
    resets_at: datetime


@dataclass(frozen=True, slots=True)
class BudgetStanding:
    window_minutes: int
    max_share: float
    used_share: float
    # When the last window the grant was charged in resets; None before any charge.
    resets_at: datetime | None


def budget_charges(
    previous: list[BudgetWindow], current: list[BudgetWindow]
) -> list[tuple[int, datetime, float]]:
    """``(minutes, resets_at, share)`` the reporting grant is charged."""
    charges: list[tuple[int, datetime, float]] = []
    for window in current:
        before = next((w for w in previous if w.minutes == window.minutes), None)
        if before is None:
            continue
        gap = normalize_utc(window.resets_at) - normalize_utc(before.resets_at)
        if abs(gap) < SAME_WINDOW:
            share = window.utilization - before.utilization
        elif gap > timedelta(0):
            share = window.utilization
        else:
            share = 0.0
        if share > 0:
            charges.append((window.minutes, normalize_utc(window.resets_at), share))
    return charges


async def charge_link_budget(
    session: AsyncSession,
    *,
    grant_id: str,
    credential_id: str,
    previous: list[BudgetWindow],
    current: list[BudgetWindow],
    now: datetime,
) -> None:
    """Add a report's charges to the grant's use; the caller commits.

    The caller holds the credential row locked, so charges of one plan do not
    interleave.
    """
    charges = budget_charges(previous, current)
    if not charges:
        return
    await session.execute(delete(LinkBudgetUse).where(LinkBudgetUse.resets_at <= now))
    for minutes, resets_at, share in charges:
        row = await session.get(
            LinkBudgetUse, (grant_id, credential_id, minutes, resets_at)
        )
        if row is None:
            session.add(
                LinkBudgetUse(
                    grant_id=grant_id,
                    credential_id=credential_id,
                    window_minutes=minutes,
                    resets_at=resets_at,
                    share=share,
                )
            )
        else:
            row.share += share


def parse_budget(value: list[dict[str, float]] | None) -> list[tuple[int, float]]:
    """``(window_minutes, max_share)`` of a stored budget, shortest window first."""
    return sorted(
        (int(entry["window_minutes"]), float(entry["max_share"]))
        for entry in value or []
    )


async def link_budget_standings(
    session: AsyncSession,
    *,
    grant_id: str,
    budget: list[tuple[int, float]],
    credential_ids: list[str],
    now: datetime,
) -> dict[str, list[BudgetStanding]]:
    """Each budget window as it stands for each of the plans."""
    standings: dict[str, list[BudgetStanding]] = {cid: [] for cid in credential_ids}
    if not budget or not credential_ids:
        return standings
    rows = (
        await session.scalars(
            select(LinkBudgetUse).where(
                LinkBudgetUse.grant_id == grant_id,
                LinkBudgetUse.credential_id.in_(credential_ids),
                LinkBudgetUse.resets_at > now,
            )
        )
    ).all()
    for credential_id in credential_ids:
        for minutes, max_share in budget:
            live = [
                row
                for row in rows
                if row.credential_id == credential_id and row.window_minutes == minutes
            ]
            standings[credential_id].append(
                BudgetStanding(
                    window_minutes=minutes,
                    max_share=max_share,
                    used_share=min(1.0, sum(row.share for row in live)),
                    resets_at=max(
                        (normalize_utc(row.resets_at) for row in live), default=None
                    ),
                )
            )
    return standings


def over_budget_until(standings: list[BudgetStanding]) -> tuple[bool, datetime | None]:
    """Whether the plan is at its budget, and when it is back (None: unknown)."""
    over = [s for s in standings if s.used_share >= s.max_share]
    if not over:
        return False, None
    if any(s.resets_at is None for s in over):
        return True, None
    return True, max(s.resets_at for s in over if s.resets_at is not None)


def valid_budget(entries: list[tuple[int, float]]) -> bool:
    minutes = [m for m, _ in entries]
    return (
        len(entries) <= 8
        and len(set(minutes)) == len(minutes)
        and all(m > 0 and 0 < share <= 1 for m, share in entries)
    )
