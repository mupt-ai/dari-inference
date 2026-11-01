"""Session pins: the (model, reasoning effort) a session-pinned router holds."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from agent_host.db import ModelRouter, RoutingSessionPin
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from .errors import OrganizationNotFoundError

# A pin unused this long is dropped; its session reselects on the next turn.
SESSION_PIN_RETENTION = timedelta(days=30)
# Serving a pin refreshes its retention at most this often, so an active
# session keeps its pin without a write on every turn.
SESSION_PIN_REFRESH = timedelta(days=1)


@dataclass(frozen=True, slots=True)
class SessionPin:
    model: str
    reasoning_effort: str


async def lookup_session_pin(
    session: AsyncSession,
    *,
    router_id: str,
    pin_key: str,
) -> SessionPin | None:
    now = datetime.now(tz=UTC)
    record = await session.scalar(
        select(RoutingSessionPin).where(
            RoutingSessionPin.router_id == router_id,
            RoutingSessionPin.pin_key == pin_key,
            RoutingSessionPin.updated_at >= now - SESSION_PIN_RETENTION,
        )
    )
    if record is None:
        return None
    refreshed = await session.execute(
        update(RoutingSessionPin)
        .where(
            RoutingSessionPin.router_id == router_id,
            RoutingSessionPin.pin_key == pin_key,
            RoutingSessionPin.updated_at < now - SESSION_PIN_REFRESH,
        )
        .values(updated_at=now)
        .execution_options(synchronize_session=False)
    )
    if refreshed.rowcount:
        await session.commit()
    return SessionPin(model=record.model, reasoning_effort=record.reasoning_effort)


async def upsert_session_pin(
    session: AsyncSession,
    *,
    router_id: str,
    pin_key: str,
    model: str,
    reasoning_effort: str,
) -> None:
    if await session.get(ModelRouter, router_id) is None:
        raise OrganizationNotFoundError(f"Unknown router {router_id!r}.")
    now = datetime.now(tz=UTC)
    await session.execute(
        _pin_insert(session)
        .values(
            router_id=router_id,
            pin_key=pin_key,
            model=model,
            reasoning_effort=reasoning_effort,
            created_at=now,
            updated_at=now,
        )
        .on_conflict_do_update(
            index_elements=[RoutingSessionPin.router_id, RoutingSessionPin.pin_key],
            set_={
                "model": model,
                "reasoning_effort": reasoning_effort,
                "updated_at": now,
            },
        )
    )
    await session.commit()


def _pin_insert(session: AsyncSession):
    dialect = session.get_bind().dialect.name
    if dialect == "postgresql":
        return postgresql_insert(RoutingSessionPin)
    if dialect == "sqlite":
        return sqlite_insert(RoutingSessionPin)
    raise RuntimeError(f"Unsupported database dialect {dialect!r}.")
