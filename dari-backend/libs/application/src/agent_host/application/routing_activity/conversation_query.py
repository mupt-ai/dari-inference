"""SQL grouping and shared-filter handling for routing conversations."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal
from sqlalchemy import ColumnElement, and_, case, func, literal, or_, select, text, true
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only
from sqlalchemy.sql.selectable import Subquery

from agent_host.db import (
    ModelRouter,
    OrganizationApiKey,
    RoutingRequest,
    RoutingToolSkillEvent,
    User,
)

from .query import (
    ActivityCriterion,
    RoutingActivityModelsFilters,
    activity_source_protocol,
    base_criteria,
    dimension_criteria,
    validated_models_filters,
)
from .conversation_types import (
    CONVERSATIONS_MAX_LIMIT,
    ConversationGroupKey,
    RoutingConversationFilters,
    RoutingConversationSkillEvent,
)
from .sql import (
    activity_agent_session_key,
    activity_conversation_key,
    nullable_columns_equal,
)


@dataclass(frozen=True, slots=True)
class ConversationTotals:
    conversation_count: int
    model_switches: int
    conversations_with_model_switches: int


@dataclass(frozen=True, slots=True)
class ConversationGroupPage:
    groups: tuple[ConversationGroupKey, ...]
    totals: ConversationTotals


async def load_conversation_skill_events(
    session: AsyncSession,
    request_ids: tuple[str, ...],
) -> dict[str, tuple[RoutingConversationSkillEvent, ...]]:
    if not request_ids:
        return {}
    rows = (
        await session.execute(
            select(RoutingToolSkillEvent)
            .where(
                RoutingToolSkillEvent.routing_request_id.in_(request_ids),
                RoutingToolSkillEvent.event_type.in_(("skill_use", "skill_load")),
            )
            .order_by(
                RoutingToolSkillEvent.routing_request_id,
                RoutingToolSkillEvent.ordinal,
            )
        )
    ).scalars()
    grouped: dict[str, list[RoutingConversationSkillEvent]] = {}
    for row in rows:
        grouped.setdefault(row.routing_request_id, []).append(
            RoutingConversationSkillEvent(
                event_type=row.event_type,
                capability_id=row.capability_id,
                observed_name=row.observed_name,
                skill_version=row.skill_version,
                evidence_source=row.evidence_source,
            )
        )
    return {request_id: tuple(events) for request_id, events in grouped.items()}


def validated_conversation_filters(
    filters: RoutingConversationFilters,
) -> RoutingConversationFilters:
    if filters.user_id is not None and filters.api_key_id is not None:
        raise ValueError("Select at most one person or API key.")
    if filters.sort_by not in {
        "last_active",
        "messages",
        "model_steps",
        "model_switches",
        "spend",
        "tokens",
    }:
        raise ValueError("Unsupported conversation sort column.")
    if filters.sort_direction not in {"asc", "desc"}:
        raise ValueError("Unsupported conversation sort direction.")
    if not 1 <= filters.limit <= CONVERSATIONS_MAX_LIMIT:
        raise ValueError(
            f"Conversation page limit must be between 1 and {CONVERSATIONS_MAX_LIMIT}."
        )
    if filters.offset < 0:
        raise ValueError("Conversation page offset must be non-negative.")
    search = filters.search.strip()
    if len(search) > 200:
        raise ValueError("Conversation search must be at most 200 characters.")

    api_key_values = [*filters.api_key_ids]
    if filters.api_key_id is not None:
        api_key_values.append(filters.api_key_id)
    user_values = [*filters.user_ids]
    if filters.user_id is not None:
        user_values.append(filters.user_id)
    common = validated_models_filters(
        RoutingActivityModelsFilters(
            start=filters.start,
            end=filters.end,
            source_protocols=filters.source_protocols,
            router_id=filters.router_id,
            api_key_ids=tuple(api_key_values),
            user_ids=tuple(user_values),
            models=filters.models,
            provider=filters.provider,
            status=filters.status,
            key_source=filters.key_source,
        )
    )
    return RoutingConversationFilters(
        start=common.start,
        end=common.end,
        source_protocols=common.source_protocols,
        router_id=common.router_id,
        api_key_ids=common.api_key_ids,
        user_ids=common.user_ids,
        models=common.models,
        provider=common.provider,
        status=common.status,
        key_source=common.key_source,
        search=search,
        sort_by=filters.sort_by,
        sort_direction=filters.sort_direction,
        limit=filters.limit,
        offset=filters.offset,
    )


async def load_conversation_group_page(
    session: AsyncSession,
    *,
    organization_id: str,
    filters: RoutingConversationFilters,
) -> ConversationGroupPage:
    conversation_rows = select(
        _searchable_conversation_rows(organization_id, filters)
    ).cte("conversation_rows")
    sort_expression = {
        "last_active": conversation_rows.c.last_at,
        "messages": conversation_rows.c.messages_sent,
        "model_steps": conversation_rows.c.model_steps,
        "model_switches": conversation_rows.c.model_switches,
        "spend": func.coalesce(
            conversation_rows.c.provider_spend,
            Decimal("0"),
        ),
        "tokens": conversation_rows.c.provider_tokens,
    }[filters.sort_by]
    ordered_sort = (
        sort_expression.asc()
        if filters.sort_direction == "asc"
        else sort_expression.desc()
    )
    page_rows = (
        select(conversation_rows)
        .order_by(
            ordered_sort,
            conversation_rows.c.last_at.desc(),
            conversation_rows.c.source_protocol,
            conversation_rows.c.conversation_key,
        )
        .offset(filters.offset)
        .limit(filters.limit + 1)
        .cte("conversation_page")
    )
    totals = (
        select(
            func.count().label("conversation_count"),
            func.coalesce(func.sum(conversation_rows.c.model_switches), 0).label(
                "total_model_switches"
            ),
            func.coalesce(
                func.sum(
                    case(
                        (conversation_rows.c.model_switches > 0, 1),
                        else_=0,
                    )
                ),
                0,
            ).label("conversations_with_model_switches"),
        )
        .select_from(conversation_rows)
        .cte("conversation_totals")
    )
    page_sort_expression = {
        "last_active": page_rows.c.last_at,
        "messages": page_rows.c.messages_sent,
        "model_steps": page_rows.c.model_steps,
        "model_switches": page_rows.c.model_switches,
        "spend": func.coalesce(page_rows.c.provider_spend, Decimal("0")),
        "tokens": page_rows.c.provider_tokens,
    }[filters.sort_by]
    ordered_page_sort = (
        page_sort_expression.asc()
        if filters.sort_direction == "asc"
        else page_sort_expression.desc()
    )
    if session.get_bind().dialect.name == "postgresql":
        await session.execute(text("SET LOCAL plan_cache_mode = force_custom_plan"))
    result_rows = (
        await session.execute(
            select(
                page_rows,
                totals.c.conversation_count,
                totals.c.total_model_switches,
                totals.c.conversations_with_model_switches,
            )
            .select_from(totals.outerjoin(page_rows, true()))
            .order_by(
                ordered_page_sort,
                page_rows.c.last_at.desc(),
                page_rows.c.source_protocol,
                page_rows.c.conversation_key,
            )
        )
    ).all()
    totals_row = result_rows[0]
    groups = tuple(
        ConversationGroupKey(
            source_protocol=activity_source_protocol(row.source_protocol),
            conversation_key=str(row.conversation_key),
            router_id=row.router_id,
            api_key_id=row.api_key_id,
            attributed_user_id=row.attributed_user_id,
        )
        for row in result_rows
        if row.conversation_key is not None
    )
    return ConversationGroupPage(
        groups=groups,
        totals=ConversationTotals(
            conversation_count=int(totals_row.conversation_count),
            model_switches=int(totals_row.total_model_switches),
            conversations_with_model_switches=int(
                totals_row.conversations_with_model_switches
            ),
        ),
    )


def _searchable_conversation_rows(
    organization_id: str,
    filters: RoutingConversationFilters,
) -> Subquery:
    conversation_key = activity_agent_session_key()
    first_at = func.min(RoutingRequest.received_at)
    last_at = func.max(RoutingRequest.received_at)
    model_steps = func.count(RoutingRequest.id)
    messages_sent = func.sum(
        case((RoutingRequest.request_kind == "user_message", 1), else_=0)
    )
    provider_tokens = func.sum(func.coalesce(RoutingRequest.provider_total_tokens, 0))
    provider_spend = func.sum(RoutingRequest.provider_total_cost_usd)
    correlation_match = (
        func.max(
            case(
                (
                    or_(
                        RoutingRequest.conversation_id.icontains(
                            filters.search,
                            autoescape=True,
                        ),
                        RoutingRequest.request_id.icontains(
                            filters.search,
                            autoescape=True,
                        ),
                        RoutingRequest.client_request_id.icontains(
                            filters.search,
                            autoescape=True,
                        ),
                    ),
                    1,
                ),
                else_=0,
            )
        )
        if filters.search
        else literal(0)
    )
    criteria = conversation_criteria(organization_id, filters)
    grouped = (
        select(
            RoutingRequest.source_protocol.label("source_protocol"),
            conversation_key.label("conversation_key"),
            RoutingRequest.router_id.label("router_id"),
            RoutingRequest.api_key_id.label("api_key_id"),
            RoutingRequest.attributed_user_id.label("attributed_user_id"),
            first_at.label("first_at"),
            last_at.label("last_at"),
            messages_sent.label("messages_sent"),
            model_steps.label("model_steps"),
            provider_tokens.label("provider_tokens"),
            provider_spend.label("provider_spend"),
            correlation_match.label("correlation_match"),
        )
        .where(*criteria)
        .group_by(
            RoutingRequest.source_protocol,
            conversation_key,
            RoutingRequest.router_id,
            RoutingRequest.api_key_id,
            RoutingRequest.attributed_user_id,
        )
        .subquery()
    )
    switches = _switches_by_conversation(criteria)
    model_switches = func.coalesce(switches.c.model_switches, 0)
    relation = grouped.outerjoin(
        switches,
        and_(
            grouped.c.source_protocol == switches.c.source_protocol,
            grouped.c.conversation_key == switches.c.conversation_key,
            nullable_columns_equal(grouped.c.router_id, switches.c.router_id),
            nullable_columns_equal(grouped.c.api_key_id, switches.c.api_key_id),
            nullable_columns_equal(
                grouped.c.attributed_user_id,
                switches.c.attributed_user_id,
            ),
        ),
    )
    if filters.search:
        relation = (
            relation.outerjoin(
                ModelRouter,
                and_(
                    ModelRouter.id == grouped.c.router_id,
                    ModelRouter.organization_id == organization_id,
                ),
            )
            .outerjoin(
                OrganizationApiKey,
                and_(
                    OrganizationApiKey.id == grouped.c.api_key_id,
                    OrganizationApiKey.organization_id == organization_id,
                ),
            )
            .outerjoin(User, User.id == grouped.c.attributed_user_id)
        )
    statement = select(
        grouped.c.source_protocol,
        grouped.c.conversation_key,
        grouped.c.router_id,
        grouped.c.api_key_id,
        grouped.c.attributed_user_id,
        grouped.c.first_at,
        grouped.c.last_at,
        grouped.c.messages_sent,
        grouped.c.model_steps,
        grouped.c.provider_tokens,
        grouped.c.provider_spend,
        grouped.c.correlation_match,
        model_switches.label("model_switches"),
    ).select_from(relation)
    if filters.search:
        statement = statement.where(
            _conversation_search_criterion(
                grouped,
                organization_id=organization_id,
                query=filters.search,
            )
        )
    return statement.subquery()


def _conversation_search_criterion(
    grouped: Subquery,
    *,
    organization_id: str,
    query: str,
) -> ActivityCriterion:
    latest_title = (
        select(RoutingRequest.conversation_title)
        .where(
            RoutingRequest.organization_id == organization_id,
            RoutingRequest.source_protocol == grouped.c.source_protocol,
            activity_agent_session_key() == grouped.c.conversation_key,
            nullable_columns_equal(
                RoutingRequest.router_id,
                grouped.c.router_id,
            ),
            nullable_columns_equal(
                RoutingRequest.api_key_id,
                grouped.c.api_key_id,
            ),
            nullable_columns_equal(
                RoutingRequest.attributed_user_id,
                grouped.c.attributed_user_id,
            ),
            RoutingRequest.conversation_title.is_not(None),
        )
        .order_by(RoutingRequest.received_at.desc(), RoutingRequest.id.desc())
        .limit(1)
        .scalar_subquery()
    )
    return or_(
        grouped.c.correlation_match == 1,
        grouped.c.conversation_key.icontains(query, autoescape=True),
        grouped.c.router_id.icontains(query, autoescape=True),
        ModelRouter.name.icontains(query, autoescape=True),
        grouped.c.api_key_id.icontains(query, autoescape=True),
        OrganizationApiKey.label.icontains(query, autoescape=True),
        OrganizationApiKey.key_prefix.icontains(query, autoescape=True),
        grouped.c.attributed_user_id.icontains(query, autoescape=True),
        User.display_name.icontains(query, autoescape=True),
        User.email.icontains(query, autoescape=True),
        latest_title.icontains(query, autoescape=True),
    )


async def load_conversation_group_records(
    session: AsyncSession,
    *,
    organization_id: str,
    filters: RoutingConversationFilters,
    keys: tuple[ConversationGroupKey, ...],
) -> list[RoutingRequest]:
    if not keys:
        return []
    result = await session.execute(
        select(RoutingRequest)
        .options(
            load_only(
                RoutingRequest.id,
                RoutingRequest.source_protocol,
                RoutingRequest.router_id,
                RoutingRequest.api_key_id,
                RoutingRequest.attributed_user_id,
                RoutingRequest.request_kind,
                RoutingRequest.conversation_id,
                RoutingRequest.agent_session_id,
                RoutingRequest.conversation_title,
                RoutingRequest.zdr,
                RoutingRequest.status,
                RoutingRequest.selected_model,
                RoutingRequest.selected_provider,
                RoutingRequest.provider_total_tokens,
                RoutingRequest.provider_total_cost_usd,
                RoutingRequest.provider_pricing_known,
                RoutingRequest.received_at,
                raiseload=True,
            )
        )
        .where(
            *conversation_criteria(organization_id, filters),
            or_(*(group_condition(key) for key in keys)),
        )
        .order_by(RoutingRequest.received_at, RoutingRequest.id)
    )
    return list(result.scalars())


async def load_conversation_titles(
    session: AsyncSession,
    *,
    organization_id: str,
    keys: tuple[ConversationGroupKey, ...],
) -> dict[ConversationGroupKey, str]:
    """Load stable titles even when their first request predates the page window."""
    if not keys:
        return {}
    result = await session.execute(
        select(RoutingRequest)
        .options(
            load_only(
                RoutingRequest.id,
                RoutingRequest.source_protocol,
                RoutingRequest.router_id,
                RoutingRequest.api_key_id,
                RoutingRequest.attributed_user_id,
                RoutingRequest.conversation_id,
                RoutingRequest.agent_session_id,
                RoutingRequest.conversation_title,
                RoutingRequest.received_at,
                raiseload=True,
            )
        )
        .where(
            RoutingRequest.organization_id == organization_id,
            RoutingRequest.conversation_title.is_not(None),
            or_(*(group_condition(key) for key in keys)),
        )
        .order_by(RoutingRequest.received_at, RoutingRequest.id)
    )
    titles: dict[ConversationGroupKey, str] = {}
    for record in result.scalars():
        if record.conversation_title:
            # Last-wins: a later regenerated title (e.g. the turn-10 re-run
            # from the routing backend) overrides the first-turn title for
            # the conversation. Rows are ordered by received_at, so the
            # latest non-empty title wins.
            titles[record_group_key(record)] = record.conversation_title
    return titles


def conversation_criteria(
    organization_id: str,
    filters: RoutingConversationFilters,
) -> tuple[ActivityCriterion, ...]:
    common = RoutingActivityModelsFilters(
        start=filters.start,
        end=filters.end,
        source_protocols=filters.source_protocols,
        router_id=filters.router_id,
        api_key_ids=filters.api_key_ids,
        user_ids=filters.user_ids,
        models=filters.models,
        provider=filters.provider,
        status=filters.status,
        key_source=filters.key_source,
    )
    return (
        *base_criteria(organization_id, common),
        *dimension_criteria(common),
    )


def group_condition(key: ConversationGroupKey) -> ActivityCriterion:
    conversation_key = activity_agent_session_key()
    return and_(
        RoutingRequest.source_protocol == key.source_protocol,
        conversation_key == key.conversation_key,
        _nullable_equal(RoutingRequest.router_id, key.router_id),
        _nullable_equal(RoutingRequest.api_key_id, key.api_key_id),
        _nullable_equal(RoutingRequest.attributed_user_id, key.attributed_user_id),
    )


def record_group_key(record: RoutingRequest) -> ConversationGroupKey:
    return ConversationGroupKey(
        source_protocol=activity_source_protocol(record.source_protocol),
        conversation_key=record.agent_session_id or record.conversation_id or record.id,
        router_id=record.router_id,
        api_key_id=record.api_key_id,
        attributed_user_id=record.attributed_user_id,
    )


def records_by_group(
    records: Iterable[RoutingRequest],
) -> dict[ConversationGroupKey, list[RoutingRequest]]:
    grouped: dict[ConversationGroupKey, list[RoutingRequest]] = {}
    for record in records:
        grouped.setdefault(record_group_key(record), []).append(record)
    return grouped


def _switches_by_conversation(
    criteria: tuple[ActivityCriterion, ...],
) -> Subquery:
    conversation_key = activity_agent_session_key()
    context_run_key = activity_conversation_key()
    partition = (
        RoutingRequest.source_protocol,
        context_run_key,
        RoutingRequest.router_id,
        RoutingRequest.api_key_id,
        RoutingRequest.attributed_user_id,
    )
    model_history = (
        select(
            RoutingRequest.source_protocol.label("source_protocol"),
            conversation_key.label("conversation_key"),
            RoutingRequest.router_id.label("router_id"),
            RoutingRequest.api_key_id.label("api_key_id"),
            RoutingRequest.attributed_user_id.label("attributed_user_id"),
            RoutingRequest.selected_model.label("model"),
            func.lag(RoutingRequest.selected_model)
            .over(
                partition_by=partition,
                order_by=(RoutingRequest.received_at, RoutingRequest.id),
            )
            .label("previous_model"),
        )
        .where(*criteria, RoutingRequest.selected_model.is_not(None))
        .subquery()
    )
    switch_count = func.sum(
        case(
            (
                and_(
                    model_history.c.previous_model.is_not(None),
                    model_history.c.model != model_history.c.previous_model,
                ),
                1,
            ),
            else_=0,
        )
    )
    return (
        select(
            model_history.c.source_protocol,
            model_history.c.conversation_key,
            model_history.c.router_id,
            model_history.c.api_key_id,
            model_history.c.attributed_user_id,
            switch_count.label("model_switches"),
        )
        .group_by(
            model_history.c.source_protocol,
            model_history.c.conversation_key,
            model_history.c.router_id,
            model_history.c.api_key_id,
            model_history.c.attributed_user_id,
        )
        .subquery()
    )


def _nullable_equal(
    column: ColumnElement[str | None],
    value: str | None,
) -> ActivityCriterion:
    return column.is_(None) if value is None else column == value
