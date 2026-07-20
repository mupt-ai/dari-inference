"""Organization-wide activity aggregates over persisted routing requests."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.db import ModelRouter, OrganizationApiKey, RoutingRequest, User

from .organizations import _require_admin_membership

ACTIVITY_SOURCE_PROTOCOL = "openai_chat"
SELECTOR_UNRESOLVED_MODEL = "selector-unresolved"
MAX_ACTIVITY_RANGE = timedelta(days=366)
ALLOWED_BUCKET_SECONDS = frozenset(
    {
        60,
        5 * 60,
        15 * 60,
        30 * 60,
        24 * 60 * 60,
        7 * 24 * 60 * 60,
        30 * 24 * 60 * 60,
    }
)


@dataclass(frozen=True, slots=True)
class RoutingActivityFilters:
    start: datetime
    end: datetime
    bucket_seconds: int
    router_id: str | None = None
    api_key_ids: tuple[str, ...] = ()
    user_ids: tuple[str, ...] = ()
    models: tuple[str, ...] = ()
    provider: str | None = None
    status: str | None = None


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


@dataclass(frozen=True, slots=True)
class RoutingActivitySeriesPoint:
    bucket_start: datetime
    model: str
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
    provider: str | None
    model_steps: int


@dataclass(frozen=True, slots=True)
class RoutingActivityTopApiKey:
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
class RoutingActivityRouterOption:
    id: str
    name: str


@dataclass(frozen=True, slots=True)
class RoutingActivityApiKeyOption:
    id: str
    label: str
    key_prefix: str
    assigned_user_id: str | None
    assigned_user_name: str | None


@dataclass(frozen=True, slots=True)
class RoutingActivityUserOption:
    id: str
    name: str
    email: str


@dataclass(frozen=True, slots=True)
class RoutingActivityModelOption:
    id: str
    providers: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class RoutingActivityFilterOptions:
    routers: tuple[RoutingActivityRouterOption, ...]
    api_keys: tuple[RoutingActivityApiKeyOption, ...]
    users: tuple[RoutingActivityUserOption, ...]
    models: tuple[RoutingActivityModelOption, ...]
    providers: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class RoutingActivityOverview:
    start: datetime
    end: datetime
    bucket_seconds: int
    summary: RoutingActivitySummary
    series: tuple[RoutingActivitySeriesPoint, ...]
    model_mix: tuple[RoutingActivityModelMix, ...]
    top_api_keys: tuple[RoutingActivityTopApiKey, ...]
    filter_options: RoutingActivityFilterOptions


class RoutingActivityService:
    """Read organization-scoped Chat Completions activity."""

    async def overview(
        self,
        session: AsyncSession,
        organization_id: str,
        *,
        user_id: str,
        filters: RoutingActivityFilters,
    ) -> RoutingActivityOverview:
        await _require_admin_membership(
            session,
            organization_id=organization_id,
            user_id=user_id,
        )
        normalized = _validated_filters(filters)
        base_criteria = _base_criteria(organization_id, normalized)
        filtered_criteria = [
            *base_criteria,
            *_dimension_criteria(normalized),
        ]
        series = await _load_series(session, normalized, filtered_criteria)
        return RoutingActivityOverview(
            start=normalized.start,
            end=normalized.end,
            bucket_seconds=normalized.bucket_seconds,
            summary=_summary(series),
            series=series,
            model_mix=_model_mix(series),
            top_api_keys=await _load_top_api_keys(session, filtered_criteria),
            filter_options=await _load_filter_options(
                session,
                organization_id,
                base_criteria,
            ),
        )


def _validated_filters(filters: RoutingActivityFilters) -> RoutingActivityFilters:
    start = _as_utc(filters.start, name="from")
    end = _as_utc(filters.end, name="to")
    if end <= start:
        raise ValueError("Activity 'to' must be later than 'from'.")
    if end - start > MAX_ACTIVITY_RANGE:
        raise ValueError("Activity ranges cannot exceed 366 days.")
    if filters.bucket_seconds not in ALLOWED_BUCKET_SECONDS:
        raise ValueError("Unsupported activity bucket size.")
    bucket_count = (end - start).total_seconds() / filters.bucket_seconds
    if bucket_count > 1000:
        raise ValueError("Activity range contains too many time buckets.")
    return RoutingActivityFilters(
        start=start,
        end=end,
        bucket_seconds=filters.bucket_seconds,
        router_id=filters.router_id,
        api_key_ids=tuple(dict.fromkeys(filters.api_key_ids)),
        user_ids=tuple(dict.fromkeys(filters.user_ids)),
        models=tuple(dict.fromkeys(filters.models)),
        provider=filters.provider,
        status=filters.status,
    )


def _as_utc(value: datetime, *, name: str) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"Activity '{name}' must include a timezone offset.")
    return value.astimezone(UTC)


def _base_criteria(
    organization_id: str,
    filters: RoutingActivityFilters,
) -> list[object]:
    return [
        RoutingRequest.organization_id == organization_id,
        RoutingRequest.source_protocol == ACTIVITY_SOURCE_PROTOCOL,
        RoutingRequest.received_at >= filters.start,
        RoutingRequest.received_at < filters.end,
    ]


def _dimension_criteria(
    filters: RoutingActivityFilters,
) -> list[object]:
    criteria: list[object] = []
    if filters.router_id:
        criteria.append(RoutingRequest.router_id == filters.router_id)
    if filters.api_key_ids or filters.user_ids:
        identity_conditions: list[object] = []
        if filters.api_key_ids:
            identity_conditions.append(
                RoutingRequest.api_key_id.in_(filters.api_key_ids)
            )
        if filters.user_ids:
            identity_conditions.append(
                RoutingRequest.attributed_user_id.in_(filters.user_ids)
            )
        criteria.append(or_(*identity_conditions))
    if filters.models:
        model_ids = tuple(
            model for model in filters.models if model != SELECTOR_UNRESOLVED_MODEL
        )
        model_conditions: list[object] = []
        if model_ids:
            model_conditions.append(RoutingRequest.selected_model.in_(model_ids))
        if SELECTOR_UNRESOLVED_MODEL in filters.models:
            model_conditions.append(RoutingRequest.selected_model.is_(None))
        criteria.append(or_(*model_conditions))
    if filters.provider:
        criteria.append(RoutingRequest.selected_provider == filters.provider)
    if filters.status:
        criteria.append(RoutingRequest.status == filters.status)
    return criteria


async def _load_series(
    session: AsyncSession,
    filters: RoutingActivityFilters,
    criteria: list[object],
) -> tuple[RoutingActivitySeriesPoint, ...]:
    bucket_index = _bucket_index(session, filters.start, filters.bucket_seconds)
    model = func.coalesce(RoutingRequest.selected_model, SELECTOR_UNRESOLVED_MODEL)
    provider = RoutingRequest.selected_provider
    statement = (
        select(
            bucket_index.label("bucket_index"),
            model.label("model"),
            provider.label("provider"),
            _messages_sent().label("messages_sent"),
            func.count(RoutingRequest.id).label("model_steps"),
            _sum(RoutingRequest.provider_input_tokens).label("input_tokens"),
            _sum(RoutingRequest.provider_cache_read_tokens).label("cache_read_tokens"),
            _sum(RoutingRequest.provider_cache_write_tokens).label(
                "cache_write_tokens"
            ),
            _sum(RoutingRequest.provider_output_tokens).label("output_tokens"),
            _sum(RoutingRequest.provider_total_tokens).label("total_tokens"),
            func.sum(RoutingRequest.provider_total_cost_usd).label("provider_spend"),
            _pricing_count(True).label("priced_steps"),
            _pricing_count(False).label("unpriced_steps"),
            _predicted_warm_count().label("predicted_warm"),
            _predicted_warm_without_read_count().label("predicted_warm_without_read"),
        )
        .where(*criteria)
        .group_by(bucket_index, model, provider)
        .order_by(bucket_index, model, provider)
    )
    rows = (await session.execute(statement)).all()
    return tuple(
        RoutingActivitySeriesPoint(
            bucket_start=filters.start
            + timedelta(seconds=int(row.bucket_index) * filters.bucket_seconds),
            model=str(row.model),
            provider=str(row.provider) if row.provider is not None else None,
            messages_sent=int(row.messages_sent or 0),
            model_steps=int(row.model_steps or 0),
            provider_input_tokens=int(row.input_tokens or 0),
            provider_cache_read_tokens=int(row.cache_read_tokens or 0),
            provider_cache_write_tokens=int(row.cache_write_tokens or 0),
            provider_output_tokens=int(row.output_tokens or 0),
            provider_total_tokens=int(row.total_tokens or 0),
            provider_spend_usd=_decimal_text(row.provider_spend),
            priced_model_steps=int(row.priced_steps or 0),
            unpriced_model_steps=int(row.unpriced_steps or 0),
            predicted_warm_requests=int(row.predicted_warm or 0),
            predicted_warm_without_cache_read=int(row.predicted_warm_without_read or 0),
        )
        for row in rows
    )


def _bucket_index(
    session: AsyncSession,
    start: datetime,
    bucket_seconds: int,
) -> object:
    bind = session.get_bind()
    if bind.dialect.name == "postgresql":
        elapsed_seconds = func.extract("epoch", RoutingRequest.received_at - start)
    else:
        elapsed_seconds = (
            func.julianday(RoutingRequest.received_at) - func.julianday(start)
        ) * 86400
    return func.floor(elapsed_seconds / bucket_seconds)


def _sum(column: object) -> object:
    return func.coalesce(func.sum(column), 0)


def _messages_sent() -> object:
    return func.coalesce(
        func.sum(case((RoutingRequest.request_kind == "user_message", 1), else_=0)),
        0,
    )


def _pricing_count(pricing_known: bool) -> object:
    pricing_condition = (
        RoutingRequest.provider_pricing_known.is_(True)
        if pricing_known
        else RoutingRequest.provider_pricing_known.is_(False)
    )
    condition = and_(
        pricing_condition,
        RoutingRequest.selected_model.is_not(None),
        RoutingRequest.selected_provider.is_not(None),
    )
    return func.coalesce(func.sum(case((condition, 1), else_=0)), 0)


def _predicted_warm_count() -> object:
    return func.coalesce(
        func.sum(case((RoutingRequest.prefix_warm_tokens > 0, 1), else_=0)),
        0,
    )


def _predicted_warm_without_read_count() -> object:
    condition = and_(
        RoutingRequest.prefix_warm_tokens > 0,
        func.coalesce(RoutingRequest.provider_cache_read_tokens, 0) == 0,
    )
    return func.coalesce(func.sum(case((condition, 1), else_=0)), 0)


def _summary(
    series: tuple[RoutingActivitySeriesPoint, ...],
) -> RoutingActivitySummary:
    spend = _sum_decimal_text(point.provider_spend_usd for point in series)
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
        provider_spend_usd=spend,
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
    totals: dict[tuple[str, str | None], int] = {}
    for point in series:
        key = (point.model, point.provider)
        totals[key] = totals.get(key, 0) + point.model_steps
    return tuple(
        RoutingActivityModelMix(model=model, provider=provider, model_steps=steps)
        for (model, provider), steps in sorted(
            totals.items(), key=lambda item: (-item[1], item[0][0])
        )
    )


async def _load_top_api_keys(
    session: AsyncSession,
    criteria: list[object],
) -> tuple[RoutingActivityTopApiKey, ...]:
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
    statement = (
        select(
            RoutingRequest.api_key_id,
            OrganizationApiKey.label,
            OrganizationApiKey.key_prefix,
            assigned_user_id.label("assigned_user_id"),
            assigned_user_name.label("assigned_user_name"),
            _messages_sent().label("messages_sent"),
            func.count(RoutingRequest.id).label("model_steps"),
            _sum(RoutingRequest.provider_total_tokens).label("total_tokens"),
            spend.label("provider_spend"),
            _pricing_count(True).label("priced_steps"),
            _pricing_count(False).label("unpriced_steps"),
            func.max(RoutingRequest.received_at).label("latest_at"),
        )
        .outerjoin(
            OrganizationApiKey,
            OrganizationApiKey.id == RoutingRequest.api_key_id,
        )
        .outerjoin(
            User,
            User.id == RoutingRequest.attributed_user_id,
        )
        .where(*criteria)
        .group_by(
            RoutingRequest.api_key_id,
            OrganizationApiKey.label,
            OrganizationApiKey.key_prefix,
        )
        .order_by(
            _messages_sent().desc(),
            spend.desc().nulls_last(),
            RoutingRequest.api_key_id,
        )
        .limit(20)
    )
    rows = (await session.execute(statement)).all()
    return tuple(
        RoutingActivityTopApiKey(
            api_key_id=row.api_key_id,
            label=row.label or "Unattributed",
            key_prefix=row.key_prefix,
            assigned_user_id=row.assigned_user_id,
            assigned_user_name=row.assigned_user_name,
            messages_sent=int(row.messages_sent or 0),
            model_steps=int(row.model_steps or 0),
            provider_total_tokens=int(row.total_tokens or 0),
            provider_spend_usd=_decimal_text(row.provider_spend),
            priced_model_steps=int(row.priced_steps or 0),
            unpriced_model_steps=int(row.unpriced_steps or 0),
            latest_at=row.latest_at,
        )
        for row in rows
    )


async def _load_filter_options(
    session: AsyncSession,
    organization_id: str,
    base_criteria: list[object],
) -> RoutingActivityFilterOptions:
    router_rows = (
        await session.execute(
            select(RoutingRequest.router_id, ModelRouter.name)
            .outerjoin(ModelRouter, ModelRouter.id == RoutingRequest.router_id)
            .where(*base_criteria, RoutingRequest.router_id.is_not(None))
            .distinct()
            .order_by(ModelRouter.name, RoutingRequest.router_id)
        )
    ).all()
    key_rows = (
        await session.execute(
            select(
                OrganizationApiKey.id,
                OrganizationApiKey.label,
                OrganizationApiKey.key_prefix,
                func.coalesce(
                    OrganizationApiKey.created_for_user_id,
                    OrganizationApiKey.attributed_to_user_id,
                ).label("assigned_user_id"),
                User.display_name,
                User.email,
            )
            .join(
                RoutingRequest,
                RoutingRequest.api_key_id == OrganizationApiKey.id,
            )
            .outerjoin(
                User,
                User.id
                == func.coalesce(
                    OrganizationApiKey.created_for_user_id,
                    OrganizationApiKey.attributed_to_user_id,
                ),
            )
            .where(
                *base_criteria,
                OrganizationApiKey.organization_id == organization_id,
            )
            .distinct()
            .order_by(OrganizationApiKey.label, OrganizationApiKey.id)
        )
    ).all()
    user_rows = (
        await session.execute(
            select(
                RoutingRequest.attributed_user_id,
                User.display_name,
                User.email,
            )
            .join(User, User.id == RoutingRequest.attributed_user_id)
            .where(*base_criteria, RoutingRequest.attributed_user_id.is_not(None))
            .distinct()
            .order_by(User.display_name, User.email, RoutingRequest.attributed_user_id)
        )
    ).all()
    model_rows = (
        await session.execute(
            select(
                func.coalesce(
                    RoutingRequest.selected_model,
                    SELECTOR_UNRESOLVED_MODEL,
                ).label("model"),
                RoutingRequest.selected_provider,
            )
            .where(*base_criteria)
            .distinct()
            .order_by("model", RoutingRequest.selected_provider)
        )
    ).all()

    api_keys: list[RoutingActivityApiKeyOption] = []
    for row in key_rows:
        assigned_name = row.display_name or row.email
        api_keys.append(
            RoutingActivityApiKeyOption(
                id=row.id,
                label=row.label,
                key_prefix=row.key_prefix,
                assigned_user_id=row.assigned_user_id,
                assigned_user_name=assigned_name,
            )
        )

    users = tuple(
        RoutingActivityUserOption(
            id=row.attributed_user_id,
            name=row.display_name or row.email,
            email=row.email,
        )
        for row in user_rows
    )

    providers_by_model: dict[str, set[str]] = {}
    providers: set[str] = set()
    for row in model_rows:
        model = str(row.model)
        model_providers = providers_by_model.setdefault(model, set())
        if row.selected_provider is not None:
            provider = str(row.selected_provider)
            model_providers.add(provider)
            providers.add(provider)

    return RoutingActivityFilterOptions(
        routers=tuple(
            RoutingActivityRouterOption(
                id=row.router_id, name=row.name or row.router_id
            )
            for row in router_rows
        ),
        api_keys=tuple(api_keys),
        users=users,
        models=tuple(
            RoutingActivityModelOption(
                id=model,
                providers=tuple(sorted(model_providers)),
            )
            for model, model_providers in sorted(providers_by_model.items())
        ),
        providers=tuple(sorted(providers)),
    )


def _decimal_text(value: object) -> str | None:
    if value is None:
        return None
    return str(Decimal(str(value)))


def _sum_decimal_text(values: Iterable[str | None]) -> str | None:
    total = Decimal("0")
    found = False
    for value in values:
        if value is None:
            continue
        total += Decimal(value)
        found = True
    return str(total) if found else None
