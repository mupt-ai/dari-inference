"""Overview aggregates for organization routing activity."""

from __future__ import annotations

from collections.abc import Iterable
import dataclasses
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal

from sqlalchemy import ColumnElement, and_, case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.contracts import ReasoningEffort
from agent_host.db import OrganizationApiKey, RoutingRequest, User

from .query import (
    SELECTOR_UNRESOLVED_MODEL,
    ActivityCriteria,
    RoutingActivityFilters,
    decimal_text,
    messages_sent_expression,
    pricing_count_expression,
    sum_expression,
)
from .savings import load_savings_estimates
from .sql import activity_bucket_index, activity_thinking_level, thinking_level_value


@dataclass(frozen=True, slots=True)
class RoutingActivitySummary:
    messages_sent: int
    model_steps: int
    provider_input_tokens: int
    provider_cache_read_tokens: int
    provider_cache_write_tokens: int
    provider_output_tokens: int
    provider_total_tokens: int
    provider_spend_usd: str | None
    priced_model_steps: int
    unpriced_model_steps: int
    predicted_warm_requests: int
    predicted_warm_without_cache_read: int
    savings_vs_most_expensive_usd: str | None = None


@dataclass(frozen=True, slots=True)
class RoutingActivitySeriesPoint:
    bucket_start: datetime
    model: str
    thinking_level: ReasoningEffort | None
    provider: str | None
    messages_sent: int
    model_steps: int
    provider_input_tokens: int
    provider_cache_read_tokens: int
    provider_cache_write_tokens: int
    provider_output_tokens: int
    provider_total_tokens: int
    provider_spend_usd: str | None
    priced_model_steps: int
    unpriced_model_steps: int
    predicted_warm_requests: int
    predicted_warm_without_cache_read: int


@dataclass(frozen=True, slots=True)
class RoutingActivityModelMix:
    model: str
    thinking_level: ReasoningEffort | None
    provider: str | None
    model_steps: int


@dataclass(frozen=True, slots=True)
class RoutingActivityApiKey:
    api_key_id: str | None
    label: str
    key_prefix: str | None
    assigned_user_id: str | None
    assigned_user_name: str | None
    messages_sent: int
    model_steps: int
    provider_total_tokens: int
    provider_spend_usd: str | None
    priced_model_steps: int
    unpriced_model_steps: int
    latest_at: datetime


@dataclass(frozen=True, slots=True)
class RoutingActivityKeySource:
    """Usage for one way of paying for inference within the current filters.

    Subscription steps are served by a personal Codex/Claude Code plan, so
    their spend is what the same traffic would have cost on the provider API,
    not an amount anyone was charged.
    """

    key_source: str | None
    model_steps: int
    provider_input_tokens: int
    provider_cache_read_tokens: int
    provider_cache_write_tokens: int
    provider_output_tokens: int
    provider_total_tokens: int
    provider_spend_usd: str | None
    priced_model_steps: int
    unpriced_model_steps: int


@dataclass(frozen=True, slots=True)
class RoutingActivityOverview:
    start: datetime
    end: datetime
    bucket_seconds: int
    summary: RoutingActivitySummary
    series: tuple[RoutingActivitySeriesPoint, ...]
    model_mix: tuple[RoutingActivityModelMix, ...]
    api_keys: tuple[RoutingActivityApiKey, ...]
    key_sources: tuple[RoutingActivityKeySource, ...]


@dataclass(frozen=True, slots=True)
class RoutingActivitySeries:
    start: datetime
    end: datetime
    bucket_seconds: int
    summary: RoutingActivitySummary
    series: tuple[RoutingActivitySeriesPoint, ...]


async def load_activity_series(
    session: AsyncSession,
    *,
    filters: RoutingActivityFilters,
    criteria: ActivityCriteria,
) -> RoutingActivitySeries:
    series = await _load_series(session, filters, criteria)
    return RoutingActivitySeries(
        start=filters.start,
        end=filters.end,
        bucket_seconds=filters.bucket_seconds,
        summary=_summary(series),
        series=series,
    )


async def load_activity_overview(
    session: AsyncSession,
    *,
    filters: RoutingActivityFilters,
    criteria: ActivityCriteria,
) -> RoutingActivityOverview:
    activity = await load_activity_series(
        session,
        filters=filters,
        criteria=criteria,
    )
    summary = await _summary_with_savings(
        session,
        activity.summary,
        criteria=criteria,
    )
    return RoutingActivityOverview(
        start=activity.start,
        end=activity.end,
        bucket_seconds=activity.bucket_seconds,
        summary=summary,
        series=activity.series,
        model_mix=_model_mix(activity.series),
        api_keys=await _load_api_keys(session, criteria),
        key_sources=await _load_key_sources(session, criteria),
    )


async def _summary_with_savings(
    session: AsyncSession,
    summary: RoutingActivitySummary,
    *,
    criteria: ActivityCriteria,
) -> RoutingActivitySummary:
    """Augment the summary with aggregate savings vs each router's benchmark."""
    savings = await load_savings_estimates(
        session,
        criteria=criteria,
    )
    return dataclasses.replace(
        summary,
        savings_vs_most_expensive_usd=savings.total,
    )


async def _load_series(
    session: AsyncSession,
    filters: RoutingActivityFilters,
    criteria: ActivityCriteria,
) -> tuple[RoutingActivitySeriesPoint, ...]:
    bucket_index = activity_bucket_index(
        session,
        filters.start,
        filters.bucket_seconds,
    )
    model = func.coalesce(RoutingRequest.selected_model, SELECTOR_UNRESOLVED_MODEL)
    thinking_level = activity_thinking_level()
    provider = RoutingRequest.selected_provider
    rows = (
        await session.execute(
            select(
                bucket_index.label("bucket_index"),
                model.label("model"),
                thinking_level.label("thinking_level"),
                provider.label("provider"),
                messages_sent_expression().label("messages_sent"),
                func.count(RoutingRequest.id).label("model_steps"),
                sum_expression(RoutingRequest.provider_input_tokens).label(
                    "input_tokens"
                ),
                sum_expression(RoutingRequest.provider_cache_read_tokens).label(
                    "cache_read_tokens"
                ),
                sum_expression(RoutingRequest.provider_cache_write_tokens).label(
                    "cache_write_tokens"
                ),
                sum_expression(RoutingRequest.provider_output_tokens).label(
                    "output_tokens"
                ),
                sum_expression(RoutingRequest.provider_total_tokens).label(
                    "total_tokens"
                ),
                func.sum(RoutingRequest.provider_total_cost_usd).label(
                    "provider_spend"
                ),
                pricing_count_expression(True).label("priced_steps"),
                pricing_count_expression(False).label("unpriced_steps"),
                _predicted_warm_count().label("predicted_warm"),
                _predicted_warm_without_read_count().label(
                    "predicted_warm_without_read"
                ),
            )
            .where(*criteria)
            .group_by(bucket_index, model, thinking_level, provider)
            .order_by(bucket_index, model, thinking_level, provider)
        )
    ).all()
    return tuple(
        RoutingActivitySeriesPoint(
            bucket_start=filters.start
            + timedelta(seconds=int(row.bucket_index) * filters.bucket_seconds),
            model=str(row.model),
            thinking_level=thinking_level_value(row.thinking_level),
            provider=str(row.provider) if row.provider is not None else None,
            messages_sent=int(row.messages_sent or 0),
            model_steps=int(row.model_steps or 0),
            provider_input_tokens=int(row.input_tokens or 0),
            provider_cache_read_tokens=int(row.cache_read_tokens or 0),
            provider_cache_write_tokens=int(row.cache_write_tokens or 0),
            provider_output_tokens=int(row.output_tokens or 0),
            provider_total_tokens=int(row.total_tokens or 0),
            provider_spend_usd=decimal_text(row.provider_spend),
            priced_model_steps=int(row.priced_steps or 0),
            unpriced_model_steps=int(row.unpriced_steps or 0),
            predicted_warm_requests=int(row.predicted_warm or 0),
            predicted_warm_without_cache_read=int(row.predicted_warm_without_read or 0),
        )
        for row in rows
    )


def _predicted_warm_count() -> ColumnElement[int]:
    return func.coalesce(
        func.sum(case((RoutingRequest.prefix_warm_tokens > 0, 1), else_=0)),
        0,
    )


def _predicted_warm_without_read_count() -> ColumnElement[int]:
    condition = and_(
        RoutingRequest.prefix_warm_tokens > 0,
        func.coalesce(RoutingRequest.provider_cache_read_tokens, 0) == 0,
    )
    return func.coalesce(func.sum(case((condition, 1), else_=0)), 0)


def _summary(
    series: tuple[RoutingActivitySeriesPoint, ...],
) -> RoutingActivitySummary:
    return RoutingActivitySummary(
        messages_sent=sum(point.messages_sent for point in series),
        model_steps=sum(point.model_steps for point in series),
        provider_input_tokens=sum(point.provider_input_tokens for point in series),
        provider_cache_read_tokens=sum(
            point.provider_cache_read_tokens for point in series
        ),
        provider_cache_write_tokens=sum(
            point.provider_cache_write_tokens for point in series
        ),
        provider_output_tokens=sum(point.provider_output_tokens for point in series),
        provider_total_tokens=sum(point.provider_total_tokens for point in series),
        provider_spend_usd=_sum_decimal_text(
            point.provider_spend_usd for point in series
        ),
        priced_model_steps=sum(point.priced_model_steps for point in series),
        unpriced_model_steps=sum(point.unpriced_model_steps for point in series),
        predicted_warm_requests=sum(point.predicted_warm_requests for point in series),
        predicted_warm_without_cache_read=sum(
            point.predicted_warm_without_cache_read for point in series
        ),
    )


def _model_mix(
    series: tuple[RoutingActivitySeriesPoint, ...],
) -> tuple[RoutingActivityModelMix, ...]:
    totals: dict[tuple[str, ReasoningEffort | None, str | None], int] = {}
    for point in series:
        key = (point.model, point.thinking_level, point.provider)
        totals[key] = totals.get(key, 0) + point.model_steps
    return tuple(
        RoutingActivityModelMix(
            model=model,
            thinking_level=thinking_level,
            provider=provider,
            model_steps=steps,
        )
        for (model, thinking_level, provider), steps in sorted(
            totals.items(),
            key=lambda item: (-item[1], item[0][0]),
        )
    )


async def _load_api_keys(
    session: AsyncSession,
    criteria: ActivityCriteria,
) -> tuple[RoutingActivityApiKey, ...]:
    spend = func.sum(RoutingRequest.provider_total_cost_usd)
    attribution_count = func.count(
        func.distinct(
            func.coalesce(RoutingRequest.attributed_user_id, "__unassigned__")
        )
    )
    assigned_user_id = case(
        (attribution_count == 1, func.max(RoutingRequest.attributed_user_id)),
        else_=None,
    )
    assigned_user_name = case(
        (
            attribution_count == 1,
            func.max(func.coalesce(User.display_name, User.email)),
        ),
        else_="Multiple People",
    )
    rows = (
        await session.execute(
            select(
                RoutingRequest.api_key_id,
                OrganizationApiKey.label,
                OrganizationApiKey.key_prefix,
                assigned_user_id.label("assigned_user_id"),
                assigned_user_name.label("assigned_user_name"),
                messages_sent_expression().label("messages_sent"),
                func.count(RoutingRequest.id).label("model_steps"),
                sum_expression(RoutingRequest.provider_total_tokens).label(
                    "total_tokens"
                ),
                spend.label("provider_spend"),
                pricing_count_expression(True).label("priced_steps"),
                pricing_count_expression(False).label("unpriced_steps"),
                func.max(RoutingRequest.received_at).label("latest_at"),
            )
            .outerjoin(
                OrganizationApiKey,
                OrganizationApiKey.id == RoutingRequest.api_key_id,
            )
            .outerjoin(User, User.id == RoutingRequest.attributed_user_id)
            .where(*criteria)
            .group_by(
                RoutingRequest.api_key_id,
                OrganizationApiKey.label,
                OrganizationApiKey.key_prefix,
            )
            .order_by(
                messages_sent_expression().desc(),
                spend.desc().nulls_last(),
                RoutingRequest.api_key_id,
            )
        )
    ).all()
    return tuple(
        RoutingActivityApiKey(
            api_key_id=row.api_key_id,
            label=row.label or "Unattributed",
            key_prefix=row.key_prefix,
            assigned_user_id=row.assigned_user_id,
            assigned_user_name=row.assigned_user_name,
            messages_sent=int(row.messages_sent or 0),
            model_steps=int(row.model_steps or 0),
            provider_total_tokens=int(row.total_tokens or 0),
            provider_spend_usd=decimal_text(row.provider_spend),
            priced_model_steps=int(row.priced_steps or 0),
            unpriced_model_steps=int(row.unpriced_steps or 0),
            latest_at=row.latest_at,
        )
        for row in rows
    )


async def _load_key_sources(
    session: AsyncSession,
    criteria: ActivityCriteria,
) -> tuple[RoutingActivityKeySource, ...]:
    spend = func.sum(RoutingRequest.provider_total_cost_usd)
    rows = (
        await session.execute(
            select(
                RoutingRequest.provider_key_source.label("key_source"),
                func.count(RoutingRequest.id).label("model_steps"),
                sum_expression(RoutingRequest.provider_input_tokens).label(
                    "input_tokens"
                ),
                sum_expression(RoutingRequest.provider_cache_read_tokens).label(
                    "cache_read_tokens"
                ),
                sum_expression(RoutingRequest.provider_cache_write_tokens).label(
                    "cache_write_tokens"
                ),
                sum_expression(RoutingRequest.provider_output_tokens).label(
                    "output_tokens"
                ),
                sum_expression(RoutingRequest.provider_total_tokens).label(
                    "total_tokens"
                ),
                spend.label("provider_spend"),
                pricing_count_expression(True).label("priced_steps"),
                pricing_count_expression(False).label("unpriced_steps"),
            )
            .where(*criteria)
            .group_by(RoutingRequest.provider_key_source)
            .order_by(spend.desc().nulls_last(), RoutingRequest.provider_key_source)
        )
    ).all()
    return tuple(
        RoutingActivityKeySource(
            key_source=row.key_source,
            model_steps=int(row.model_steps or 0),
            provider_input_tokens=int(row.input_tokens or 0),
            provider_cache_read_tokens=int(row.cache_read_tokens or 0),
            provider_cache_write_tokens=int(row.cache_write_tokens or 0),
            provider_output_tokens=int(row.output_tokens or 0),
            provider_total_tokens=int(row.total_tokens or 0),
            provider_spend_usd=decimal_text(row.provider_spend),
            priced_model_steps=int(row.priced_steps or 0),
            unpriced_model_steps=int(row.unpriced_steps or 0),
        )
        for row in rows
    )


def _sum_decimal_text(values: Iterable[str | None]) -> str | None:
    total = Decimal("0")
    found = False
    for value in values:
        if value is None:
            continue
        total += Decimal(value)
        found = True
    return str(total) if found else None
