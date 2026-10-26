"""Canonical SQL expressions shared by routing Activity queries."""

from __future__ import annotations

from datetime import datetime
from typing import Literal, TypeVar, cast

from sqlalchemy import and_, case, func, or_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from agent_host.contracts import REASONING_EFFORT_VALUES, ReasoningEffort
from agent_host.db import RoutingRequest

ActivityIdentityKey = tuple[Literal["person", "api_key"], str | None]
_ColumnValue = TypeVar("_ColumnValue")


def activity_bucket_index(
    session: AsyncSession,
    start: datetime,
    bucket_seconds: int,
) -> ColumnElement[int]:
    """Return the dialect-specific zero-based time bucket expression."""

    if session.get_bind().dialect.name == "postgresql":
        elapsed_seconds = func.extract("epoch", RoutingRequest.received_at - start)
    else:
        elapsed_seconds = (
            func.julianday(RoutingRequest.received_at) - func.julianday(start)
        ) * 86400
    return func.floor(elapsed_seconds / bucket_seconds)


def activity_conversation_id() -> ColumnElement[str | None]:
    """Normalize blank persisted conversation IDs to missing values."""

    return func.nullif(RoutingRequest.conversation_id, "")


def activity_thinking_level() -> ColumnElement[str | None]:
    """Return the thinking level of the model/thinking-level pair that served."""

    return RoutingRequest.decision_details["selected_reasoning_effort"].as_string()


def thinking_level_value(value: object) -> ReasoningEffort | None:
    """Coerce a persisted thinking level, dropping unknown values."""

    if isinstance(value, str) and value in REASONING_EFFORT_VALUES:
        return cast(ReasoningEffort, value)
    return None


def activity_conversation_key() -> ColumnElement[str]:
    """Return the persisted conversation ID or the request row ID fallback."""

    return func.coalesce(activity_conversation_id(), RoutingRequest.id)


def activity_agent_session_key() -> ColumnElement[str]:
    """Group harness context runs under their stable agent session."""

    return func.coalesce(
        func.nullif(RoutingRequest.agent_session_id, ""),
        activity_conversation_id(),
        RoutingRequest.id,
    )


def activity_identity_api_key() -> ColumnElement[str | None]:
    """Attribute unassigned traffic to its API key, but people to the person."""

    return case(
        (RoutingRequest.attributed_user_id.is_(None), RoutingRequest.api_key_id),
        else_=None,
    )


def activity_identity_key(
    attributed_user_id: str | None,
    identity_api_key_id: str | None,
) -> ActivityIdentityKey:
    """Build the canonical in-memory key for an attributed Activity identity."""

    if attributed_user_id is not None:
        return ("person", attributed_user_id)
    if identity_api_key_id is not None:
        return ("api_key", identity_api_key_id)
    return ("api_key", None)


def nullable_columns_equal(
    left: ColumnElement[_ColumnValue],
    right: ColumnElement[_ColumnValue],
) -> ColumnElement[bool]:
    """Compare nullable SQL expressions with nulls treated as equal."""

    return or_(left == right, and_(left.is_(None), right.is_(None)))
