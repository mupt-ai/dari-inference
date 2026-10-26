"""Model allocation and transition aggregates for routing activity."""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from datetime import datetime
from math import ceil

from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.selectable import CTE

from agent_host.contracts import ReasoningEffort
from agent_host.db import RoutingRequest

from .query import (
    SELECTOR_UNRESOLVED_MODEL,
    ActivityCriteria,
    ActivityCriterion,
    RoutingActivityModelsFilters,
    decimal_text,
    identity_criteria,
    pricing_count_expression,
    sum_expression,
)
from .savings import load_savings_estimates
from .sql import (
    activity_conversation_id,
    activity_thinking_level,
    thinking_level_value,
)

MAX_MODEL_TRANSITIONS = 200


@dataclass(frozen=True, slots=True)
class RoutingActivityModelsSummary:
    model_steps: int
    observed_conversations: int
    switched_conversations: int
    model_switches: int
    thinking_level_switches: int
    cross_provider_switches: int
    savings_vs_most_expensive_usd: str | None = None


@dataclass(frozen=True, slots=True)
class RoutingActivityModel:
    model: str
    thinking_level: ReasoningEffort | None
    provider: str | None
    model_steps: int
    provider_input_tokens: int
    provider_cache_read_tokens: int
    provider_cache_write_tokens: int
    provider_output_tokens: int
    provider_total_tokens: int
    provider_spend_usd: str | None
    priced_model_steps: int
    unpriced_model_steps: int
    provider_latency_p95_ms: int | None
    non_completed_steps: int
    savings_vs_most_expensive_usd: str | None = None


@dataclass(frozen=True, slots=True)
class RoutingActivityModelTransition:
    from_model: str
    from_thinking_level: ReasoningEffort | None
    from_provider: str
    to_model: str
    to_thinking_level: ReasoningEffort | None
    to_provider: str
    occurrences: int
    conversations: int
    tool_continuations: int


@dataclass(frozen=True, slots=True)
class RoutingActivityModels:
    start: datetime
    end: datetime
    summary: RoutingActivityModelsSummary
    models: tuple[RoutingActivityModel, ...]
    transitions: tuple[RoutingActivityModelTransition, ...]


async def load_models_activity(
    session: AsyncSession,
    *,
    filters: RoutingActivityModelsFilters,
    base_criteria: ActivityCriteria,
    filtered_criteria: ActivityCriteria,
) -> RoutingActivityModels:
    models = await _load_model_activity(session, filtered_criteria)
    transition_rows = _transition_rows(
        [*base_criteria, *identity_criteria(filters)],
        filters,
    )
    (
        model_switches,
        thinking_level_switches,
        cross_provider_switches,
        switched_conversations,
        transitions,
    ) = await _load_transition_activity(session, transition_rows)

    # Compute savings vs most expensive model per router
    savings = await load_savings_estimates(
        session,
        criteria=filtered_criteria,
    )
    models_with_savings: list[RoutingActivityModel] = []
    for model in models:
        savings_for_model = (
            savings.by_model.get((model.model, model.thinking_level, model.provider))
            if model.provider is not None
            else None
        )
        models_with_savings.append(
            dataclasses.replace(
                model,
                savings_vs_most_expensive_usd=savings_for_model,
            )
        )
    models = tuple(models_with_savings)

    return RoutingActivityModels(
        start=filters.start,
        end=filters.end,
        summary=RoutingActivityModelsSummary(
            model_steps=sum(item.model_steps for item in models),
            observed_conversations=await _load_observed_conversation_count(
                session,
                filtered_criteria,
            ),
            switched_conversations=switched_conversations,
            model_switches=model_switches,
            thinking_level_switches=thinking_level_switches,
            cross_provider_switches=cross_provider_switches,
            savings_vs_most_expensive_usd=savings.total,
        ),
        models=models,
        transitions=transitions,
    )


async def _load_model_activity(
    session: AsyncSession,
    criteria: ActivityCriteria,
) -> tuple[RoutingActivityModel, ...]:
    model = func.coalesce(RoutingRequest.selected_model, SELECTOR_UNRESOLVED_MODEL)
    thinking_level = activity_thinking_level()
    provider = RoutingRequest.selected_provider
    statement = (
        select(
            model.label("model"),
            thinking_level.label("thinking_level"),
            provider.label("provider"),
            func.count(RoutingRequest.id).label("model_steps"),
            sum_expression(RoutingRequest.provider_input_tokens).label("input_tokens"),
            sum_expression(RoutingRequest.provider_cache_read_tokens).label(
                "cache_read_tokens"
            ),
            sum_expression(RoutingRequest.provider_cache_write_tokens).label(
                "cache_write_tokens"
            ),
            sum_expression(RoutingRequest.provider_output_tokens).label(
                "output_tokens"
            ),
            sum_expression(RoutingRequest.provider_total_tokens).label("total_tokens"),
            func.sum(RoutingRequest.provider_total_cost_usd).label("provider_spend"),
            pricing_count_expression(True).label("priced_steps"),
            pricing_count_expression(False).label("unpriced_steps"),
            func.sum(case((RoutingRequest.status != "completed", 1), else_=0)).label(
                "non_completed_steps"
            ),
        )
        .where(*criteria)
        .group_by(model, thinking_level, provider)
        .order_by(func.count(RoutingRequest.id).desc(), model, thinking_level, provider)
    )
    rows = (await session.execute(statement)).all()
    latency_p95 = await _load_provider_latency_p95(session, criteria)
    return tuple(
        RoutingActivityModel(
            model=str(row.model),
            thinking_level=thinking_level_value(row.thinking_level),
            provider=str(row.provider) if row.provider is not None else None,
            model_steps=int(row.model_steps or 0),
            provider_input_tokens=int(row.input_tokens or 0),
            provider_cache_read_tokens=int(row.cache_read_tokens or 0),
            provider_cache_write_tokens=int(row.cache_write_tokens or 0),
            provider_output_tokens=int(row.output_tokens or 0),
            provider_total_tokens=int(row.total_tokens or 0),
            provider_spend_usd=decimal_text(row.provider_spend),
            priced_model_steps=int(row.priced_steps or 0),
            unpriced_model_steps=int(row.unpriced_steps or 0),
            provider_latency_p95_ms=latency_p95.get(
                (
                    str(row.model),
                    thinking_level_value(row.thinking_level),
                    str(row.provider) if row.provider is not None else None,
                )
            ),
            non_completed_steps=int(row.non_completed_steps or 0),
        )
        for row in rows
    )


async def _load_provider_latency_p95(
    session: AsyncSession,
    criteria: ActivityCriteria,
) -> dict[tuple[str, ReasoningEffort | None, str | None], int]:
    model = func.coalesce(RoutingRequest.selected_model, SELECTOR_UNRESOLVED_MODEL)
    thinking_level = activity_thinking_level()
    provider = RoutingRequest.selected_provider
    latency_criteria = [
        *criteria,
        RoutingRequest.provider_latency_ms.is_not(None),
        RoutingRequest.provider_latency_ms > 0,
    ]
    if session.get_bind().dialect.name == "postgresql":
        percentile = func.percentile_disc(0.95).within_group(
            RoutingRequest.provider_latency_ms
        )
        rows = (
            await session.execute(
                select(
                    model.label("model"),
                    thinking_level.label("thinking_level"),
                    provider.label("provider"),
                    percentile.label("latency_p95"),
                )
                .where(*latency_criteria)
                .group_by(model, thinking_level, provider)
            )
        ).all()
        return {
            (
                str(row.model),
                thinking_level_value(row.thinking_level),
                str(row.provider) if row.provider is not None else None,
            ): int(row.latency_p95)
            for row in rows
        }

    rows = (
        await session.execute(
            select(
                model.label("model"),
                thinking_level.label("thinking_level"),
                provider.label("provider"),
                RoutingRequest.provider_latency_ms,
            ).where(*latency_criteria)
        )
    ).all()
    grouped: dict[tuple[str, ReasoningEffort | None, str | None], list[int]] = {}
    for row in rows:
        key = (
            str(row.model),
            thinking_level_value(row.thinking_level),
            str(row.provider) if row.provider is not None else None,
        )
        grouped.setdefault(key, []).append(int(row.provider_latency_ms))
    return {
        key: sorted(values)[max(0, ceil(len(values) * 0.95) - 1)]
        for key, values in grouped.items()
    }


async def _load_observed_conversation_count(
    session: AsyncSession,
    criteria: ActivityCriteria,
) -> int:
    conversation_id = activity_conversation_id()
    conversations = (
        select(
            RoutingRequest.router_id,
            RoutingRequest.api_key_id,
            RoutingRequest.attributed_user_id,
            RoutingRequest.source_protocol,
            conversation_id,
        )
        .where(
            *criteria,
            conversation_id.is_not(None),
            RoutingRequest.selected_model.is_not(None),
            RoutingRequest.selected_provider.is_not(None),
        )
        .distinct()
        .subquery()
    )
    return int(
        (
            await session.execute(select(func.count()).select_from(conversations))
        ).scalar_one()
    )


def _transition_rows(
    criteria: ActivityCriteria,
    filters: RoutingActivityModelsFilters,
) -> CTE:
    conversation_id = activity_conversation_id()
    thinking_level = activity_thinking_level()
    partition = (
        RoutingRequest.router_id,
        RoutingRequest.api_key_id,
        RoutingRequest.attributed_user_id,
        RoutingRequest.source_protocol,
        conversation_id,
    )
    ordering = (RoutingRequest.received_at, RoutingRequest.id)
    ordered = (
        select(
            RoutingRequest.router_id.label("router_id"),
            RoutingRequest.api_key_id.label("api_key_id"),
            RoutingRequest.attributed_user_id.label("attributed_user_id"),
            RoutingRequest.source_protocol.label("source_protocol"),
            conversation_id.label("conversation_id"),
            RoutingRequest.selected_model.label("to_model"),
            thinking_level.label("to_thinking_level"),
            RoutingRequest.selected_provider.label("to_provider"),
            RoutingRequest.request_kind.label("to_kind"),
            RoutingRequest.status.label("to_status"),
            func.lag(RoutingRequest.selected_model)
            .over(partition_by=partition, order_by=ordering)
            .label("from_model"),
            func.lag(thinking_level)
            .over(partition_by=partition, order_by=ordering)
            .label("from_thinking_level"),
            func.lag(RoutingRequest.selected_provider)
            .over(partition_by=partition, order_by=ordering)
            .label("from_provider"),
        )
        .where(
            *criteria,
            conversation_id.is_not(None),
            RoutingRequest.selected_model.is_not(None),
            RoutingRequest.selected_provider.is_not(None),
        )
        .cte("ordered_routing_activity")
    )
    transition_criteria: list[ActivityCriterion] = [
        ordered.c.from_model.is_not(None),
        ordered.c.from_provider.is_not(None),
        or_(
            ordered.c.from_model != ordered.c.to_model,
            ordered.c.from_provider != ordered.c.to_provider,
            ordered.c.from_thinking_level.is_distinct_from(ordered.c.to_thinking_level),
        ),
    ]
    if filters.models:
        model_ids = tuple(
            model for model in filters.models if model != SELECTOR_UNRESOLVED_MODEL
        )
        transition_criteria.append(
            ordered.c.to_model.in_(model_ids)
            if model_ids
            else ordered.c.to_model.is_(None)
        )
    if filters.provider:
        transition_criteria.append(ordered.c.to_provider == filters.provider)
    if filters.status:
        transition_criteria.append(ordered.c.to_status == filters.status)

    return (
        select(
            ordered.c.from_model,
            ordered.c.from_thinking_level,
            ordered.c.from_provider,
            ordered.c.to_model,
            ordered.c.to_thinking_level,
            ordered.c.to_provider,
            ordered.c.router_id,
            ordered.c.api_key_id,
            ordered.c.attributed_user_id,
            ordered.c.source_protocol,
            ordered.c.conversation_id,
            func.count().label("occurrences"),
            func.sum(
                case((ordered.c.to_kind == "tool_continuation", 1), else_=0)
            ).label("tool_continuations"),
        )
        .where(*transition_criteria)
        .group_by(
            ordered.c.from_model,
            ordered.c.from_thinking_level,
            ordered.c.from_provider,
            ordered.c.to_model,
            ordered.c.to_thinking_level,
            ordered.c.to_provider,
            ordered.c.router_id,
            ordered.c.api_key_id,
            ordered.c.attributed_user_id,
            ordered.c.source_protocol,
            ordered.c.conversation_id,
        )
        .cte("routing_transitions_per_conversation")
        .prefix_with("MATERIALIZED", dialect="postgresql")
    )


async def _load_transition_activity(
    session: AsyncSession,
    transition_rows: CTE,
) -> tuple[int, int, int, int, tuple[RoutingActivityModelTransition, ...]]:
    grouped = (
        select(
            transition_rows.c.from_model,
            transition_rows.c.from_thinking_level,
            transition_rows.c.from_provider,
            transition_rows.c.to_model,
            transition_rows.c.to_thinking_level,
            transition_rows.c.to_provider,
            func.sum(transition_rows.c.occurrences).label("occurrences"),
            func.count().label("conversations"),
            func.sum(transition_rows.c.tool_continuations).label("tool_continuations"),
        )
        .group_by(
            transition_rows.c.from_model,
            transition_rows.c.from_thinking_level,
            transition_rows.c.from_provider,
            transition_rows.c.to_model,
            transition_rows.c.to_thinking_level,
            transition_rows.c.to_provider,
        )
        .subquery()
    )
    # Same model and provider: only the thinking level changed.
    level_only = and_(
        grouped.c.from_model == grouped.c.to_model,
        grouped.c.from_provider == grouped.c.to_provider,
    )
    switched = (
        select(
            transition_rows.c.router_id,
            transition_rows.c.api_key_id,
            transition_rows.c.attributed_user_id,
            transition_rows.c.source_protocol,
            transition_rows.c.conversation_id,
        )
        .distinct()
        .subquery()
    )
    rows = (
        await session.execute(
            select(
                grouped,
                func.sum(case((level_only, 0), else_=grouped.c.occurrences))
                .over()
                .label("model_switches"),
                func.sum(case((level_only, grouped.c.occurrences), else_=0))
                .over()
                .label("thinking_level_switches"),
                func.sum(
                    case(
                        (
                            grouped.c.from_provider != grouped.c.to_provider,
                            grouped.c.occurrences,
                        ),
                        else_=0,
                    )
                )
                .over()
                .label("cross_provider_switches"),
                select(func.count())
                .select_from(switched)
                .scalar_subquery()
                .label("switched_conversations"),
            )
            .order_by(
                grouped.c.occurrences.desc(),
                grouped.c.from_model,
                grouped.c.from_thinking_level,
                grouped.c.to_model,
                grouped.c.to_thinking_level,
            )
            .limit(MAX_MODEL_TRANSITIONS)
        )
    ).all()
    if not rows:
        return 0, 0, 0, 0, ()
    first = rows[0]
    return (
        int(first.model_switches or 0),
        int(first.thinking_level_switches or 0),
        int(first.cross_provider_switches or 0),
        int(first.switched_conversations or 0),
        tuple(
            RoutingActivityModelTransition(
                from_model=str(row.from_model),
                from_thinking_level=thinking_level_value(row.from_thinking_level),
                from_provider=str(row.from_provider),
                to_model=str(row.to_model),
                to_thinking_level=thinking_level_value(row.to_thinking_level),
                to_provider=str(row.to_provider),
                occurrences=int(row.occurrences or 0),
                conversations=int(row.conversations or 0),
                tool_continuations=int(row.tool_continuations or 0),
            )
            for row in rows
        ),
    )
