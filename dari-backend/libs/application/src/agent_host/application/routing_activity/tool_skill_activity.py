"""Tool and skill aggregates over structured routing-request child events."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import cast

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import Select

from agent_host.db import RoutingRequest, RoutingToolSkillEvent
from agent_host.contracts import (
    RoutingSourceProtocol,
    RoutingToolSkillEvidenceSource,
)

from .query import ActivityCriteria
from .sql import activity_bucket_index
from .tool_skill_grouping import (
    skill_file_read_count,
    tool_skill_event_types,
    tool_skill_group_column,
    tool_skill_usage_count,
)
from .tool_skill_identities import (
    load_tool_skill_detail_identities,
    load_tool_skill_item_identities,
    tool_skill_top_identity,
)
from .tool_skill_types import (
    DEFAULT_SERIES_COVERAGE_PERCENT,
    DEFAULT_SERIES_COUNT,
    MAX_ACTIVITY_ITEMS,
    MAX_SELECTED_SERIES,
    RoutingToolSkillActivity,
    RoutingToolSkillAggregateSeriesPoint,
    RoutingToolSkillDetail,
    RoutingToolSkillItem,
    RoutingToolSkillInventoryPage,
    RoutingToolSkillInventoryQuery,
    RoutingToolSkillOrigin,
    RoutingToolSkillSeriesPoint,
    RoutingToolSkillSource,
    RoutingToolSkillVersion,
    ToolSkillMode,
    ToolSkillSeriesMetric,
)


@dataclass(frozen=True, slots=True)
class _ToolSkillItemRow:
    capability_id: str
    observed_name: str
    uses: int
    file_reads: int
    latest_at: datetime


async def load_tool_skill_activity(
    session: AsyncSession,
    *,
    organization_id: str,
    start: datetime,
    end: datetime,
    bucket_seconds: int,
    mode: ToolSkillMode,
    series_metric: ToolSkillSeriesMetric,
    criteria: ActivityCriteria,
    series_ids: tuple[str, ...],
) -> RoutingToolSkillActivity:
    total_uses, total_file_reads, total_items = await _load_totals(
        session, criteria, mode
    )
    item_rows = await _load_item_rows(session, criteria, mode, series_metric)
    identities = await load_tool_skill_item_identities(
        session,
        organization_id=organization_id,
        criteria=criteria,
        mode=mode,
        capability_ids=tuple(str(row.capability_id) for row in item_rows),
    )
    items = tuple(
        RoutingToolSkillItem(
            capability_id=str(row.capability_id),
            observed_name=str(row.observed_name),
            uses=int(row.uses or 0),
            file_reads=int(row.file_reads or 0),
            identity_count=len(identities.get(str(row.capability_id), ())),
            top_identity=(identities.get(str(row.capability_id), ()) or (None,))[0],
            latest_at=row.latest_at,
        )
        for row in item_rows
    )
    known_ids = {item.capability_id for item in items}
    selected_ids = (
        tuple(
            capability_id for capability_id in series_ids if capability_id in known_ids
        )
        if series_ids
        else _default_series_ids(
            items,
            total_uses=total_uses,
            total_file_reads=total_file_reads,
            series_metric=series_metric,
        )
    )
    names = {item.capability_id: item.observed_name for item in items}
    series = await _load_series(
        session,
        start=start,
        bucket_seconds=bucket_seconds,
        criteria=criteria,
        mode=mode,
        capability_ids=selected_ids,
        names=names,
    )
    aggregate_series = await _load_aggregate_series(
        session,
        start=start,
        bucket_seconds=bucket_seconds,
        criteria=criteria,
        mode=mode,
    )
    return RoutingToolSkillActivity(
        start=start,
        end=end,
        bucket_seconds=bucket_seconds,
        mode=mode,
        total_uses=total_uses,
        total_file_reads=total_file_reads,
        total_items=total_items,
        items_truncated=total_items > len(items),
        items=items,
        series=series,
        aggregate_series=aggregate_series,
        selected_series_ids=selected_ids,
    )


def _default_series_ids(
    items: tuple[RoutingToolSkillItem, ...],
    *,
    total_uses: int,
    total_file_reads: int,
    series_metric: ToolSkillSeriesMetric,
) -> tuple[str, ...]:
    if series_metric == "uses":
        total = total_uses
    elif series_metric == "file_reads":
        total = total_file_reads
    else:
        total = total_uses + total_file_reads

    selected: list[str] = []
    covered = 0
    minimum_count = min(DEFAULT_SERIES_COUNT, len(items))
    for item in items[:MAX_SELECTED_SERIES]:
        selected.append(item.capability_id)
        covered += _series_metric_value(item, series_metric)
        if len(selected) < minimum_count:
            continue
        if covered * 100 >= total * DEFAULT_SERIES_COVERAGE_PERCENT:
            break
    return tuple(selected)


def _series_metric_value(
    item: RoutingToolSkillItem,
    series_metric: ToolSkillSeriesMetric,
) -> int:
    if series_metric == "uses":
        return item.uses
    if series_metric == "file_reads":
        return item.file_reads
    return item.uses + item.file_reads


async def load_tool_skill_detail(
    session: AsyncSession,
    *,
    organization_id: str,
    start: datetime,
    end: datetime,
    bucket_seconds: int,
    mode: ToolSkillMode,
    capability_id: str,
    criteria: ActivityCriteria,
) -> RoutingToolSkillDetail | None:
    item_row = await _load_item_row(session, criteria, mode, capability_id)
    if item_row is None:
        return None
    identities = await load_tool_skill_detail_identities(
        session,
        organization_id=organization_id,
        criteria=criteria,
        mode=mode,
        capability_id=capability_id,
    )
    item = RoutingToolSkillItem(
        capability_id=capability_id,
        observed_name=str(item_row.observed_name),
        uses=int(item_row.uses or 0),
        file_reads=int(item_row.file_reads or 0),
        identity_count=len(identities),
        top_identity=tool_skill_top_identity(identities[0]) if identities else None,
        latest_at=item_row.latest_at,
    )
    return RoutingToolSkillDetail(
        start=start,
        end=end,
        bucket_seconds=bucket_seconds,
        mode=mode,
        item=item,
        series=await _load_series(
            session,
            start=start,
            bucket_seconds=bucket_seconds,
            criteria=criteria,
            mode=mode,
            capability_ids=(capability_id,),
            names={capability_id: item.observed_name},
        ),
        identities=identities,
        versions=(
            await _load_versions(session, criteria, mode, capability_id)
            if mode == "skills"
            else ()
        ),
        sources=await _load_sources(session, criteria, mode, capability_id),
        origins=(
            await _load_origins(session, criteria, mode, capability_id)
            if mode == "skills"
            else ()
        ),
    )


async def load_tool_skill_inventory(
    session: AsyncSession,
    *,
    organization_id: str,
    mode: ToolSkillMode,
    criteria: ActivityCriteria,
    query: RoutingToolSkillInventoryQuery,
) -> RoutingToolSkillInventoryPage:
    aggregate = _item_statement(criteria, mode).subquery()
    filtered = select(aggregate)
    if query.search:
        filtered = filtered.where(
            or_(
                aggregate.c.capability_id.icontains(query.search, autoescape=True),
                aggregate.c.observed_name.icontains(query.search, autoescape=True),
            )
        )
    filtered_rows = filtered.subquery()
    total_items = int(
        (
            await session.execute(select(func.count()).select_from(filtered_rows))
        ).scalar_one()
    )
    sort_expression = {
        "name": func.lower(filtered_rows.c.observed_name),
        "uses": filtered_rows.c.uses,
        "file_reads": filtered_rows.c.file_reads,
        "latest": filtered_rows.c.latest_at,
    }[query.sort_by]
    ordered_sort = (
        sort_expression.asc()
        if query.sort_direction == "asc"
        else sort_expression.desc()
    )
    rows = (
        await session.execute(
            select(filtered_rows)
            .order_by(ordered_sort, filtered_rows.c.capability_id)
            .offset(query.offset)
            .limit(query.limit + 1)
        )
    ).all()
    has_more = len(rows) > query.limit
    page_rows = rows[: query.limit]
    item_rows = [
        _ToolSkillItemRow(
            capability_id=str(row.capability_id),
            observed_name=str(row.observed_name),
            uses=int(row.uses or 0),
            file_reads=int(row.file_reads or 0),
            latest_at=row.latest_at,
        )
        for row in page_rows
    ]
    identities = await load_tool_skill_item_identities(
        session,
        organization_id=organization_id,
        criteria=criteria,
        mode=mode,
        capability_ids=tuple(row.capability_id for row in item_rows),
    )
    items = tuple(
        RoutingToolSkillItem(
            capability_id=row.capability_id,
            observed_name=row.observed_name,
            uses=row.uses,
            file_reads=row.file_reads,
            identity_count=len(identities.get(row.capability_id, ())),
            top_identity=(identities.get(row.capability_id, ()) or (None,))[0],
            latest_at=row.latest_at,
        )
        for row in item_rows
    )
    return RoutingToolSkillInventoryPage(
        total_items=total_items,
        items=items,
        next_offset=query.offset + query.limit if has_more else None,
    )


async def _load_totals(
    session: AsyncSession,
    criteria: ActivityCriteria,
    mode: ToolSkillMode,
) -> tuple[int, int, int]:
    group_column = tool_skill_group_column(mode)
    row = (
        await session.execute(
            select(
                tool_skill_usage_count(mode).label("total_uses"),
                skill_file_read_count().label("total_file_reads"),
                func.count(func.distinct(group_column)).label("total_items"),
            )
            .join(
                RoutingRequest,
                RoutingRequest.id == RoutingToolSkillEvent.routing_request_id,
            )
            .where(
                *criteria,
                RoutingToolSkillEvent.event_type.in_(tool_skill_event_types(mode)),
            )
        )
    ).one()
    return (
        int(row.total_uses or 0),
        int(row.total_file_reads or 0),
        int(row.total_items or 0),
    )


async def _load_item_rows(
    session: AsyncSession,
    criteria: ActivityCriteria,
    mode: ToolSkillMode,
    series_metric: ToolSkillSeriesMetric,
) -> list[_ToolSkillItemRow]:
    group_column = tool_skill_group_column(mode)
    usage_count = tool_skill_usage_count(mode)
    file_read_count = skill_file_read_count()
    if series_metric == "uses":
        primary_count = usage_count
        secondary_count = file_read_count
    elif series_metric == "file_reads":
        primary_count = file_read_count
        secondary_count = usage_count
    else:
        primary_count = usage_count + file_read_count
        secondary_count = usage_count
    rows = (
        await session.execute(
            _item_statement(criteria, mode)
            .order_by(
                primary_count.desc(),
                secondary_count.desc(),
                func.max(RoutingToolSkillEvent.observed_name),
                group_column,
            )
            .limit(MAX_ACTIVITY_ITEMS)
        )
    ).all()
    return [
        _ToolSkillItemRow(
            capability_id=str(row.capability_id),
            observed_name=str(row.observed_name),
            uses=int(row.uses or 0),
            file_reads=int(row.file_reads or 0),
            latest_at=row.latest_at,
        )
        for row in rows
    ]


async def _load_item_row(
    session: AsyncSession,
    criteria: ActivityCriteria,
    mode: ToolSkillMode,
    capability_id: str,
) -> _ToolSkillItemRow | None:
    group_column = tool_skill_group_column(mode)
    row = (
        await session.execute(
            _item_statement(criteria, mode).where(group_column == capability_id)
        )
    ).one_or_none()
    if row is None:
        return None
    return _ToolSkillItemRow(
        capability_id=str(row.capability_id),
        observed_name=str(row.observed_name),
        uses=int(row.uses or 0),
        file_reads=int(row.file_reads or 0),
        latest_at=row.latest_at,
    )


def _item_statement(
    criteria: ActivityCriteria,
    mode: ToolSkillMode,
) -> Select[tuple[str, str, int, int, datetime]]:
    group_column = tool_skill_group_column(mode)
    return (
        select(
            group_column.label("capability_id"),
            func.max(RoutingToolSkillEvent.observed_name).label("observed_name"),
            tool_skill_usage_count(mode).label("uses"),
            skill_file_read_count().label("file_reads"),
            func.max(RoutingRequest.received_at).label("latest_at"),
        )
        .join(
            RoutingRequest,
            RoutingRequest.id == RoutingToolSkillEvent.routing_request_id,
        )
        .where(
            *criteria,
            RoutingToolSkillEvent.event_type.in_(tool_skill_event_types(mode)),
        )
        .group_by(group_column)
    )


async def _load_series(
    session: AsyncSession,
    *,
    start: datetime,
    bucket_seconds: int,
    criteria: ActivityCriteria,
    mode: ToolSkillMode,
    capability_ids: tuple[str, ...],
    names: dict[str, str],
) -> tuple[RoutingToolSkillSeriesPoint, ...]:
    if not capability_ids:
        return ()
    group_column = tool_skill_group_column(mode)
    bucket_index = activity_bucket_index(session, start, bucket_seconds)
    rows = (
        await session.execute(
            select(
                bucket_index.label("bucket_index"),
                group_column.label("capability_id"),
                tool_skill_usage_count(mode).label("uses"),
                skill_file_read_count().label("file_reads"),
            )
            .join(
                RoutingRequest,
                RoutingRequest.id == RoutingToolSkillEvent.routing_request_id,
            )
            .where(
                *criteria,
                RoutingToolSkillEvent.event_type.in_(tool_skill_event_types(mode)),
                group_column.in_(capability_ids),
            )
            .group_by(bucket_index, group_column)
            .order_by(bucket_index, group_column)
        )
    ).all()
    return tuple(
        RoutingToolSkillSeriesPoint(
            bucket_start=start
            + timedelta(seconds=int(row.bucket_index) * bucket_seconds),
            capability_id=str(row.capability_id),
            observed_name=names.get(str(row.capability_id), str(row.capability_id)),
            uses=int(row.uses or 0),
            file_reads=int(row.file_reads or 0),
        )
        for row in rows
    )


async def _load_aggregate_series(
    session: AsyncSession,
    *,
    start: datetime,
    bucket_seconds: int,
    criteria: ActivityCriteria,
    mode: ToolSkillMode,
) -> tuple[RoutingToolSkillAggregateSeriesPoint, ...]:
    bucket_index = activity_bucket_index(session, start, bucket_seconds)
    rows = (
        await session.execute(
            select(
                bucket_index.label("bucket_index"),
                tool_skill_usage_count(mode).label("uses"),
                skill_file_read_count().label("file_reads"),
            )
            .join(
                RoutingRequest,
                RoutingRequest.id == RoutingToolSkillEvent.routing_request_id,
            )
            .where(
                *criteria,
                RoutingToolSkillEvent.event_type.in_(tool_skill_event_types(mode)),
            )
            .group_by(bucket_index)
            .order_by(bucket_index)
        )
    ).all()
    return tuple(
        RoutingToolSkillAggregateSeriesPoint(
            bucket_start=start
            + timedelta(seconds=int(row.bucket_index) * bucket_seconds),
            uses=int(row.uses or 0),
            file_reads=int(row.file_reads or 0),
        )
        for row in rows
    )


async def _load_versions(
    session: AsyncSession,
    criteria: ActivityCriteria,
    mode: ToolSkillMode,
    capability_id: str,
) -> tuple[RoutingToolSkillVersion, ...]:
    group_column = tool_skill_group_column(mode)
    rows = (
        await session.execute(
            select(
                RoutingToolSkillEvent.skill_version,
                tool_skill_usage_count(mode).label("uses"),
                skill_file_read_count().label("file_reads"),
                func.max(RoutingRequest.received_at).label("latest_at"),
            )
            .join(
                RoutingRequest,
                RoutingRequest.id == RoutingToolSkillEvent.routing_request_id,
            )
            .where(
                *criteria,
                RoutingToolSkillEvent.event_type.in_(tool_skill_event_types(mode)),
                group_column == capability_id,
            )
            .group_by(RoutingToolSkillEvent.skill_version)
            .order_by(func.max(RoutingRequest.received_at).desc())
        )
    ).all()
    return tuple(
        RoutingToolSkillVersion(
            version=row.skill_version,
            uses=int(row.uses or 0),
            file_reads=int(row.file_reads or 0),
            latest_at=row.latest_at,
        )
        for row in rows
    )


async def _load_sources(
    session: AsyncSession,
    criteria: ActivityCriteria,
    mode: ToolSkillMode,
    capability_id: str,
) -> tuple[RoutingToolSkillSource, ...]:
    group_column = tool_skill_group_column(mode)
    rows = (
        await session.execute(
            select(
                RoutingToolSkillEvent.evidence_source,
                tool_skill_usage_count(mode).label("uses"),
                skill_file_read_count().label("file_reads"),
            )
            .join(
                RoutingRequest,
                RoutingRequest.id == RoutingToolSkillEvent.routing_request_id,
            )
            .where(
                *criteria,
                RoutingToolSkillEvent.event_type.in_(tool_skill_event_types(mode)),
                group_column == capability_id,
            )
            .group_by(RoutingToolSkillEvent.evidence_source)
            .order_by(
                func.count(RoutingToolSkillEvent.id).desc(),
                RoutingToolSkillEvent.evidence_source,
            )
        )
    ).all()
    return tuple(
        RoutingToolSkillSource(
            source=cast(RoutingToolSkillEvidenceSource, str(row.evidence_source)),
            uses=int(row.uses or 0),
            file_reads=int(row.file_reads or 0),
        )
        for row in rows
    )


async def _load_origins(
    session: AsyncSession,
    criteria: ActivityCriteria,
    mode: ToolSkillMode,
    capability_id: str,
) -> tuple[RoutingToolSkillOrigin, ...]:
    group_column = tool_skill_group_column(mode)
    rows = (
        await session.execute(
            select(
                RoutingToolSkillEvent.capability_id,
                RoutingRequest.source_protocol,
                RoutingToolSkillEvent.evidence_source,
                tool_skill_usage_count(mode).label("uses"),
                skill_file_read_count().label("file_reads"),
            )
            .join(
                RoutingRequest,
                RoutingRequest.id == RoutingToolSkillEvent.routing_request_id,
            )
            .where(
                *criteria,
                RoutingToolSkillEvent.event_type.in_(tool_skill_event_types(mode)),
                group_column == capability_id,
            )
            .group_by(
                RoutingToolSkillEvent.capability_id,
                RoutingRequest.source_protocol,
                RoutingToolSkillEvent.evidence_source,
            )
            .order_by(
                func.count(RoutingToolSkillEvent.id).desc(),
                RoutingToolSkillEvent.capability_id,
                RoutingRequest.source_protocol,
                RoutingToolSkillEvent.evidence_source,
            )
        )
    ).all()
    return tuple(
        RoutingToolSkillOrigin(
            capability_id=str(row.capability_id),
            source_protocol=cast(RoutingSourceProtocol, str(row.source_protocol)),
            evidence_source=cast(
                RoutingToolSkillEvidenceSource,
                str(row.evidence_source),
            ),
            uses=int(row.uses or 0),
            file_reads=int(row.file_reads or 0),
        )
        for row in rows
    )
