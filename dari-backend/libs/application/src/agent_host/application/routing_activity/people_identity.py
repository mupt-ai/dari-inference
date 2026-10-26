"""Bounded identity-page queries for People & Keys activity."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import ColumnElement, and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.selectable import CTE

from agent_host.db import OrganizationApiKey, RoutingRequest, User

from .query import (
    SELECTOR_UNRESOLVED_MODEL,
    ActivityCriteria,
    ActivityCriterion,
    decimal_text,
    messages_sent_expression,
    sum_expression,
)
from .sql import (
    activity_agent_session_key,
    activity_identity_api_key,
    activity_identity_key,
    activity_thinking_level,
    nullable_columns_equal,
    thinking_level_value,
)
from .people_types import (
    RoutingActivityIdentity,
    RoutingActivityIdentityApiKey,
    RoutingActivityIdentityModelMix,
    RoutingActivityPeopleKeysQuery,
)


@dataclass(frozen=True, slots=True)
class _IdentityPageRow:
    attributed_user_id: str | None
    identity_api_key_id: str | None
    messages_sent: int
    model_steps: int
    api_key_count: int
    total_tokens: int
    cache_read_tokens: int
    provider_spend: Decimal | None
    latest_at: datetime
    conversations: int
    identity_name: str
    user_email: str | None


async def load_identity_page(
    session: AsyncSession,
    *,
    organization_id: str,
    criteria: ActivityCriteria,
    query: RoutingActivityPeopleKeysQuery,
) -> tuple[tuple[RoutingActivityIdentity, ...], int]:
    summary = _identity_summary(criteria)
    conversations = _conversation_counts(criteria)
    conversation_join = and_(
        nullable_columns_equal(
            summary.c.attributed_user_id,
            conversations.c.attributed_user_id,
        ),
        nullable_columns_equal(
            summary.c.identity_api_key_id,
            conversations.c.identity_api_key_id,
        ),
    )
    identity_name = func.coalesce(
        User.display_name,
        User.email,
        OrganizationApiKey.label,
        "Unattributed",
    )
    statement = (
        select(
            summary,
            func.coalesce(conversations.c.conversations, 0).label("conversations"),
            identity_name.label("identity_name"),
            User.email.label("user_email"),
        )
        .select_from(summary)
        .outerjoin(User, User.id == summary.c.attributed_user_id)
        .outerjoin(
            OrganizationApiKey,
            OrganizationApiKey.id == summary.c.identity_api_key_id,
        )
        .outerjoin(conversations, conversation_join)
        .where(*_scope_criteria(summary, query.identity_scope))
    )
    if query.search:
        statement = statement.where(
            _search_criterion(
                summary=summary,
                identity_name=identity_name,
                organization_id=organization_id,
                criteria=criteria,
                query=query.search,
            )
        )

    count_statement = select(func.count()).select_from(statement.subquery())
    identity_count = int((await session.execute(count_statement)).scalar_one())
    order_expression = _sort_expression(
        query.sort_by,
        summary=summary,
        conversations=conversations,
        identity_name=identity_name,
    )
    ordered = (
        order_expression.asc()
        if query.sort_direction == "asc"
        else order_expression.desc()
    )
    result_rows = (
        await session.execute(
            statement.order_by(
                ordered,
                func.lower(identity_name),
                func.coalesce(
                    summary.c.attributed_user_id,
                    summary.c.identity_api_key_id,
                    "",
                ),
            )
            .limit(query.limit)
            .offset(query.offset)
        )
    ).all()
    rows = [
        _IdentityPageRow(
            attributed_user_id=(
                str(row.attributed_user_id)
                if row.attributed_user_id is not None
                else None
            ),
            identity_api_key_id=(
                str(row.identity_api_key_id)
                if row.identity_api_key_id is not None
                else None
            ),
            messages_sent=int(row.messages_sent or 0),
            model_steps=int(row.model_steps or 0),
            api_key_count=int(row.api_key_count or 0),
            total_tokens=int(row.total_tokens or 0),
            cache_read_tokens=int(row.cache_read_tokens or 0),
            provider_spend=(
                Decimal(str(row.provider_spend))
                if row.provider_spend is not None
                else None
            ),
            latest_at=row.latest_at,
            conversations=int(row.conversations or 0),
            identity_name=str(row.identity_name),
            user_email=str(row.user_email) if row.user_email is not None else None,
        )
        for row in result_rows
    ]
    if not rows:
        return (), identity_count

    page_criteria = [*criteria, _page_identity_criterion(rows)]
    model_mix = await _identity_model_mix(session, page_criteria)
    key_usage_by_identity = await _identity_key_usage(session, page_criteria)
    api_key_ids = {
        key_id
        for row in rows
        for key_id in key_usage_by_identity.get(
            activity_identity_key(row.attributed_user_id, row.identity_api_key_id),
            {},
        )
    }
    api_keys = await _load_api_keys(session, organization_id, api_key_ids)
    identities = tuple(
        _identity_from_row(
            row,
            api_keys=api_keys,
            key_usage=key_usage_by_identity.get(
                activity_identity_key(
                    row.attributed_user_id,
                    row.identity_api_key_id,
                ),
                {},
            ),
            model_mix=model_mix.get(
                activity_identity_key(
                    row.attributed_user_id,
                    row.identity_api_key_id,
                ),
                (),
            ),
        )
        for row in rows
    )
    return identities, identity_count


def _identity_summary(criteria: ActivityCriteria) -> CTE:
    identity_api_key = activity_identity_api_key()
    return (
        select(
            RoutingRequest.attributed_user_id.label("attributed_user_id"),
            identity_api_key.label("identity_api_key_id"),
            messages_sent_expression().label("messages_sent"),
            func.count(RoutingRequest.id).label("model_steps"),
            func.count(func.distinct(RoutingRequest.api_key_id)).label("api_key_count"),
            sum_expression(RoutingRequest.provider_total_tokens).label("total_tokens"),
            sum_expression(RoutingRequest.provider_cache_read_tokens).label(
                "cache_read_tokens"
            ),
            func.sum(RoutingRequest.provider_total_cost_usd).label("provider_spend"),
            func.max(RoutingRequest.received_at).label("latest_at"),
        )
        .where(*criteria)
        .group_by(RoutingRequest.attributed_user_id, identity_api_key)
        .cte("routing_activity_identities")
    )


def _conversation_counts(criteria: ActivityCriteria) -> CTE:
    identity_api_key = activity_identity_api_key()
    conversation_marker = activity_agent_session_key()
    distinct_conversations = (
        select(
            RoutingRequest.attributed_user_id.label("attributed_user_id"),
            identity_api_key.label("identity_api_key_id"),
            RoutingRequest.router_id,
            RoutingRequest.api_key_id,
            RoutingRequest.source_protocol,
            conversation_marker.label("conversation_marker"),
        )
        .where(*criteria)
        .distinct()
        .subquery()
    )
    return (
        select(
            distinct_conversations.c.attributed_user_id,
            distinct_conversations.c.identity_api_key_id,
            func.count().label("conversations"),
        )
        .group_by(
            distinct_conversations.c.attributed_user_id,
            distinct_conversations.c.identity_api_key_id,
        )
        .cte("routing_activity_identity_conversations")
    )


def _scope_criteria(summary: CTE, scope: str) -> list[ActivityCriterion]:
    if scope == "people":
        return [summary.c.attributed_user_id.is_not(None)]
    if scope == "keys":
        return [summary.c.attributed_user_id.is_(None)]
    return []


def _search_criterion(
    *,
    summary: CTE,
    identity_name: ColumnElement[str],
    organization_id: str,
    criteria: ActivityCriteria,
    query: str,
) -> ActivityCriterion:
    matching_key_ids = select(OrganizationApiKey.id).where(
        OrganizationApiKey.organization_id == organization_id,
        or_(
            OrganizationApiKey.id.icontains(query, autoescape=True),
            OrganizationApiKey.label.icontains(query, autoescape=True),
            OrganizationApiKey.key_prefix.icontains(query, autoescape=True),
        ),
    )
    people_with_matching_keys = (
        select(RoutingRequest.attributed_user_id)
        .where(
            *criteria,
            RoutingRequest.attributed_user_id.is_not(None),
            RoutingRequest.api_key_id.in_(matching_key_ids),
        )
        .distinct()
    )
    return or_(
        identity_name.icontains(query, autoescape=True),
        User.email.icontains(query, autoescape=True),
        summary.c.attributed_user_id.icontains(query, autoescape=True),
        summary.c.identity_api_key_id.icontains(query, autoescape=True),
        summary.c.attributed_user_id.in_(people_with_matching_keys),
        and_(
            summary.c.attributed_user_id.is_(None),
            summary.c.identity_api_key_id.in_(matching_key_ids),
        ),
    )


def _sort_expression(
    sort_by: str,
    *,
    summary: CTE,
    conversations: CTE,
    identity_name: ColumnElement[str],
) -> ColumnElement[str | int | Decimal | datetime]:
    if sort_by == "identity":
        return func.lower(identity_name)
    if sort_by == "keys":
        return summary.c.api_key_count
    if sort_by == "conversations":
        return func.coalesce(conversations.c.conversations, 0)
    if sort_by == "messages":
        return summary.c.messages_sent
    if sort_by == "tokens":
        return summary.c.total_tokens
    if sort_by == "spend":
        return func.coalesce(summary.c.provider_spend, 0)
    return summary.c.latest_at


def _page_identity_criterion(
    rows: Sequence[_IdentityPageRow],
) -> ActivityCriterion:
    person_ids = tuple(
        str(row.attributed_user_id)
        for row in rows
        if row.attributed_user_id is not None
    )
    api_key_ids = tuple(
        str(row.identity_api_key_id)
        for row in rows
        if row.attributed_user_id is None and row.identity_api_key_id is not None
    )
    include_unattributed = any(
        row.attributed_user_id is None and row.identity_api_key_id is None
        for row in rows
    )
    conditions: list[ActivityCriterion] = []
    if person_ids:
        conditions.append(RoutingRequest.attributed_user_id.in_(person_ids))
    if api_key_ids:
        conditions.append(
            and_(
                RoutingRequest.attributed_user_id.is_(None),
                RoutingRequest.api_key_id.in_(api_key_ids),
            )
        )
    if include_unattributed:
        conditions.append(
            and_(
                RoutingRequest.attributed_user_id.is_(None),
                RoutingRequest.api_key_id.is_(None),
            )
        )
    return or_(*conditions)


async def _identity_model_mix(
    session: AsyncSession,
    criteria: ActivityCriteria,
) -> dict[tuple[str, str | None], tuple[RoutingActivityIdentityModelMix, ...]]:
    identity_api_key = activity_identity_api_key()
    model = func.coalesce(RoutingRequest.selected_model, SELECTOR_UNRESOLVED_MODEL)
    thinking_level = activity_thinking_level()
    rows = (
        await session.execute(
            select(
                RoutingRequest.attributed_user_id,
                identity_api_key.label("identity_api_key_id"),
                model.label("model"),
                thinking_level.label("thinking_level"),
                RoutingRequest.selected_provider,
                func.count(RoutingRequest.id).label("model_steps"),
            )
            .where(*criteria)
            .group_by(
                RoutingRequest.attributed_user_id,
                identity_api_key,
                model,
                thinking_level,
                RoutingRequest.selected_provider,
            )
        )
    ).all()
    grouped: dict[
        tuple[str, str | None],
        list[RoutingActivityIdentityModelMix],
    ] = defaultdict(list)
    for row in rows:
        grouped[
            activity_identity_key(
                row.attributed_user_id,
                row.identity_api_key_id,
            )
        ].append(
            RoutingActivityIdentityModelMix(
                model=str(row.model),
                thinking_level=thinking_level_value(row.thinking_level),
                provider=(
                    str(row.selected_provider)
                    if row.selected_provider is not None
                    else None
                ),
                model_steps=int(row.model_steps or 0),
            )
        )
    return {
        key: tuple(
            sorted(
                values,
                key=lambda item: (
                    -item.model_steps,
                    item.model,
                    item.thinking_level or "",
                    item.provider or "",
                ),
            )
        )
        for key, values in grouped.items()
    }


async def _identity_key_usage(
    session: AsyncSession,
    criteria: ActivityCriteria,
) -> dict[tuple[str, str | None], dict[str, int]]:
    identity_api_key = activity_identity_api_key()
    rows = (
        await session.execute(
            select(
                RoutingRequest.attributed_user_id,
                identity_api_key.label("identity_api_key_id"),
                RoutingRequest.api_key_id,
                func.count(RoutingRequest.id).label("model_steps"),
            )
            .where(*criteria, RoutingRequest.api_key_id.is_not(None))
            .group_by(
                RoutingRequest.attributed_user_id,
                identity_api_key,
                RoutingRequest.api_key_id,
            )
        )
    ).all()
    grouped: dict[tuple[str, str | None], dict[str, int]] = defaultdict(dict)
    for row in rows:
        grouped[
            activity_identity_key(
                row.attributed_user_id,
                row.identity_api_key_id,
            )
        ][str(row.api_key_id)] = int(row.model_steps or 0)
    return dict(grouped)


async def _load_api_keys(
    session: AsyncSession,
    organization_id: str,
    api_key_ids: set[str],
) -> dict[str, OrganizationApiKey]:
    if not api_key_ids:
        return {}
    api_keys = (
        await session.execute(
            select(OrganizationApiKey).where(
                OrganizationApiKey.organization_id == organization_id,
                OrganizationApiKey.id.in_(api_key_ids),
            )
        )
    ).scalars()
    return {api_key.id: api_key for api_key in api_keys}


def _identity_from_row(
    row: _IdentityPageRow,
    *,
    api_keys: dict[str, OrganizationApiKey],
    key_usage: dict[str, int],
    model_mix: tuple[RoutingActivityIdentityModelMix, ...],
) -> RoutingActivityIdentity:
    user_id = (
        str(row.attributed_user_id) if row.attributed_user_id is not None else None
    )
    api_key_id = (
        str(row.identity_api_key_id) if row.identity_api_key_id is not None else None
    )
    return RoutingActivityIdentity(
        id=(
            f"person:{user_id}"
            if user_id is not None
            else f"key:{api_key_id}"
            if api_key_id is not None
            else "unattributed"
        ),
        identity_type="person" if user_id is not None else "api_key",
        user_id=user_id,
        api_key_id=api_key_id,
        name=str(row.identity_name),
        email=str(row.user_email) if row.user_email is not None else None,
        api_keys=tuple(
            _api_key_summary(api_keys[key_id], model_steps=key_usage[key_id])
            for key_id in sorted(
                (key_id for key_id in key_usage if key_id in api_keys),
                key=lambda key_id: (api_keys[key_id].label.casefold(), key_id),
            )
        ),
        conversations=int(row.conversations or 0),
        messages_sent=int(row.messages_sent or 0),
        model_steps=int(row.model_steps or 0),
        provider_total_tokens=int(row.total_tokens or 0),
        provider_cache_read_tokens=int(row.cache_read_tokens or 0),
        provider_spend_usd=decimal_text(row.provider_spend),
        latest_at=row.latest_at,
        model_mix=model_mix,
    )


def _api_key_summary(
    api_key: OrganizationApiKey,
    *,
    model_steps: int,
) -> RoutingActivityIdentityApiKey:
    now = datetime.now(UTC)
    expires_at = api_key.expires_at
    if expires_at is not None and expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=UTC)
    if api_key.revoked_at is not None:
        status = "revoked"
    elif expires_at is not None and expires_at <= now:
        status = "expired"
    else:
        status = "active"
    return RoutingActivityIdentityApiKey(
        id=api_key.id,
        label=api_key.label,
        key_prefix=api_key.key_prefix,
        status=status,
        model_steps=model_steps,
    )
