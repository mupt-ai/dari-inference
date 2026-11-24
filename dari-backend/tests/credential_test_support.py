"""Test doubles for saving and holding organization credentials."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.application import (
    activate_user_subscription,
    active_user_subscription,
    live_user_subscriptions,
)
from agent_host.application.credentials import _active_unavailable_until
from agent_host.contracts import SubscriptionOAuthProvider


async def hold_subscription(
    session: AsyncSession,
    *,
    user_id: str,
    provider: SubscriptionOAuthProvider,
    until: datetime,
    reason: str,
    credential_id: str | None = None,
    model: str | None = None,
) -> None:
    """Hold a subscription, or one model on it, as the routing service does.

    Without ``credential_id``, the held subscription (or else the active one)
    is the one held; a hold only grows.
    """
    records = await live_user_subscriptions(session, user_id=user_id, provider=provider)
    if credential_id is not None:
        record = next(r for r in records if r.id == credential_id)
    else:
        held = [r for r in records if _active_unavailable_until(r) is not None]
        record = (
            max(held, key=_active_unavailable_until)
            if held
            else active_user_subscription(records)
        )
    assert record is not None
    if model is not None:
        record.model_holds = {
            **(record.model_holds or {}),
            model: {"until": until.isoformat(), "reason": reason},
        }
    else:
        current = _active_unavailable_until(record)
        if current is None or until > current:
            record.unavailable_until = until
            record.unavailable_reason = reason
        activate_user_subscription(records)
    await session.commit()


class StaticProviderKeyChecker:
    """Reject exactly the given keys and record every key checked."""

    def __init__(self, rejected: frozenset[str] = frozenset()) -> None:
        self.rejected = rejected
        self.checked: list[tuple[str, str]] = []

    async def rejects(self, *, provider: str, key: str) -> bool:
        self.checked.append((provider, key))
        return key in self.rejected
