"""Shared filtering and SQL expressions for routing activity reads."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import TypeAlias

from sqlalchemy import (
    ColumnElement,
    ColumnExpressionArgument,
    and_,
    case,
    func,
    or_,
    select,
)
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.contracts import RoutingSourceProtocol
from agent_host.db import ModelRouter, OrganizationApiKey, RoutingRequest, User

CHAT_ACTIVITY_SOURCE_PROTOCOL: RoutingSourceProtocol = "openai_chat"
CHAT_ACTIVITY_SOURCE_PROTOCOLS: tuple[RoutingSourceProtocol, ...] = (
    CHAT_ACTIVITY_SOURCE_PROTOCOL,
)
SUPPORTED_ACTIVITY_SOURCE_PROTOCOLS: tuple[RoutingSourceProtocol, ...] = (
    "openai_chat",
    "openai_responses",
    "anthropic_messages",
)
SELECTOR_UNRESOLVED_MODEL = "selector-unresolved"
MAX_ACTIVITY_RANGE = timedelta(days=366)
ActivityCriterion: TypeAlias = ColumnElement[bool]
ActivityCriteria: TypeAlias = Sequence[ActivityCriterion]
RoutingActivitySourceProtocols: TypeAlias = tuple[RoutingSourceProtocol, ...]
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
    source_protocols: RoutingActivitySourceProtocols
    router_id: str | None = None
    api_key_ids: tuple[str, ...] = ()
    user_ids: tuple[str, ...] = ()
    models: tuple[str, ...] = ()
    provider: str | None = None
    status: str | None = None
    key_source: str | None = None


@dataclass(frozen=True, slots=True)
class RoutingActivityModelsFilters:
    start: datetime
    end: datetime
    source_protocols: RoutingActivitySourceProtocols
    router_id: str | None = None
    api_key_ids: tuple[str, ...] = ()
    user_ids: tuple[str, ...] = ()
    models: tuple[str, ...] = ()
    provider: str | None = None
    status: str | None = None
    key_source: str | None = None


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


def validated_filters(filters: RoutingActivityFilters) -> RoutingActivityFilters:
    start, end = validated_range(filters.start, filters.end)
    if filters.bucket_seconds not in ALLOWED_BUCKET_SECONDS:
        raise ValueError("Unsupported activity bucket size.")
    bucket_count = (end - start).total_seconds() / filters.bucket_seconds
    if bucket_count > 1000:
        raise ValueError("Activity range contains too many time buckets.")
    return RoutingActivityFilters(
        start=start,
        end=end,
        bucket_seconds=filters.bucket_seconds,
        source_protocols=validated_activity_source_protocols(filters.source_protocols),
        router_id=filters.router_id,
        api_key_ids=tuple(dict.fromkeys(filters.api_key_ids)),
        user_ids=tuple(dict.fromkeys(filters.user_ids)),
        models=tuple(dict.fromkeys(filters.models)),
        provider=filters.provider,
        status=filters.status,
        key_source=filters.key_source,
    )


def validated_models_filters(
    filters: RoutingActivityModelsFilters,
) -> RoutingActivityModelsFilters:
    start, end = validated_range(filters.start, filters.end)
    return RoutingActivityModelsFilters(
        start=start,
        end=end,
        source_protocols=validated_activity_source_protocols(filters.source_protocols),
        router_id=filters.router_id,
        api_key_ids=tuple(dict.fromkeys(filters.api_key_ids)),
        user_ids=tuple(dict.fromkeys(filters.user_ids)),
        models=tuple(dict.fromkeys(filters.models)),
        provider=filters.provider,
        status=filters.status,
        key_source=filters.key_source,
    )


def validated_range(start: datetime, end: datetime) -> tuple[datetime, datetime]:
    normalized_start = as_utc(start, name="from")
    normalized_end = as_utc(end, name="to")
    if normalized_end <= normalized_start:
        raise ValueError("Activity 'to' must be later than 'from'.")
    if normalized_end - normalized_start > MAX_ACTIVITY_RANGE:
        raise ValueError("Activity ranges cannot exceed 366 days.")
    return normalized_start, normalized_end


def as_utc(value: datetime, *, name: str) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"Activity '{name}' must include a timezone offset.")
    return value.astimezone(UTC)


def base_criteria(
    organization_id: str,
    filters: RoutingActivityFilters | RoutingActivityModelsFilters,
) -> list[ActivityCriterion]:
    return [
        *organization_time_criteria(organization_id, filters),
        RoutingRequest.source_protocol.in_(
            validated_activity_source_protocols(filters.source_protocols)
        ),
    ]


def validated_activity_source_protocols(
    source_protocols: Sequence[str],
) -> RoutingActivitySourceProtocols:
    requested = set(source_protocols)
    if not requested:
        raise ValueError("Select at least one Activity source protocol.")
    unsupported = requested.difference(SUPPORTED_ACTIVITY_SOURCE_PROTOCOLS)
    if unsupported:
        names = ", ".join(sorted(unsupported))
        raise ValueError(f"Unsupported Activity source protocol: {names}.")
    return tuple(
        protocol
        for protocol in SUPPORTED_ACTIVITY_SOURCE_PROTOCOLS
        if protocol in requested
    )


def activity_source_protocol(value: str | None) -> RoutingSourceProtocol:
    """Return a typed protocol after validating a persisted database value."""
    if value == "openai_chat":
        return "openai_chat"
    if value == "openai_responses":
        return "openai_responses"
    if value == "anthropic_messages":
        return "anthropic_messages"
    raise ValueError("Routing request has an unsupported Activity source protocol.")


def organization_time_criteria(
    organization_id: str,
    filters: RoutingActivityFilters | RoutingActivityModelsFilters,
) -> list[ActivityCriterion]:
    return [
        RoutingRequest.organization_id == organization_id,
        RoutingRequest.received_at >= filters.start,
        RoutingRequest.received_at < filters.end,
    ]


def dimension_criteria(
    filters: RoutingActivityFilters | RoutingActivityModelsFilters,
) -> list[ActivityCriterion]:
    return [*identity_criteria(filters), *route_criteria(filters)]


def identity_criteria(
    filters: RoutingActivityFilters | RoutingActivityModelsFilters,
) -> list[ActivityCriterion]:
    criteria: list[ActivityCriterion] = []
    if filters.router_id:
        criteria.append(RoutingRequest.router_id == filters.router_id)
    if filters.api_key_ids or filters.user_ids:
        identity_conditions: list[ActivityCriterion] = []
        if filters.api_key_ids:
            identity_conditions.append(
                RoutingRequest.api_key_id.in_(filters.api_key_ids)
            )
        if filters.user_ids:
            identity_conditions.append(
                RoutingRequest.attributed_user_id.in_(filters.user_ids)
            )
        criteria.append(or_(*identity_conditions))
    return criteria


def route_criteria(
    filters: RoutingActivityFilters | RoutingActivityModelsFilters,
) -> list[ActivityCriterion]:
    criteria: list[ActivityCriterion] = []
    if filters.models:
        model_ids = tuple(
            model for model in filters.models if model != SELECTOR_UNRESOLVED_MODEL
        )
        model_conditions: list[ActivityCriterion] = []
        if model_ids:
            model_conditions.append(RoutingRequest.selected_model.in_(model_ids))
        if SELECTOR_UNRESOLVED_MODEL in filters.models:
            model_conditions.append(RoutingRequest.selected_model.is_(None))
        criteria.append(or_(*model_conditions))
    if filters.provider:
        criteria.append(RoutingRequest.selected_provider == filters.provider)
    if filters.status:
        criteria.append(RoutingRequest.status == filters.status)
    if filters.key_source:
        criteria.append(RoutingRequest.provider_key_source == filters.key_source)
    return criteria


def sum_expression(
    column: ColumnExpressionArgument[int | None],
) -> ColumnElement[int]:
    return func.coalesce(func.sum(column), 0)


def messages_sent_expression() -> ColumnElement[int]:
    return func.coalesce(
        func.sum(case((RoutingRequest.request_kind == "user_message", 1), else_=0)),
        0,
    )


def pricing_count_expression(pricing_known: bool) -> ColumnElement[int]:
    condition = and_(
        RoutingRequest.provider_pricing_known.is_(pricing_known),
        RoutingRequest.selected_model.is_not(None),
        RoutingRequest.selected_provider.is_not(None),
    )
    return func.coalesce(
        func.sum(case((condition, 1), else_=0)),
        0,
    )


def decimal_text(value: Decimal | int | float | str | None) -> str | None:
    if value is None:
        return None
    return str(Decimal(str(value)))


async def load_filter_options(
    session: AsyncSession,
    organization_id: str,
    criteria: ActivityCriteria,
) -> RoutingActivityFilterOptions:
    router_rows = (
        await session.execute(
            select(RoutingRequest.router_id, ModelRouter.name)
            .outerjoin(ModelRouter, ModelRouter.id == RoutingRequest.router_id)
            .where(*criteria, RoutingRequest.router_id.is_not(None))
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
            .join(RoutingRequest, RoutingRequest.api_key_id == OrganizationApiKey.id)
            .outerjoin(
                User,
                User.id
                == func.coalesce(
                    OrganizationApiKey.created_for_user_id,
                    OrganizationApiKey.attributed_to_user_id,
                ),
            )
            .where(*criteria, OrganizationApiKey.organization_id == organization_id)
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
            .where(*criteria, RoutingRequest.attributed_user_id.is_not(None))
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
            .where(*criteria)
            .distinct()
            .order_by("model", RoutingRequest.selected_provider)
        )
    ).all()

    api_keys = tuple(
        RoutingActivityApiKeyOption(
            id=row.id,
            label=row.label,
            key_prefix=row.key_prefix,
            assigned_user_id=row.assigned_user_id,
            assigned_user_name=row.display_name or row.email,
        )
        for row in key_rows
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
                id=row.router_id,
                name=row.name or row.router_id,
            )
            for row in router_rows
        ),
        api_keys=api_keys,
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
