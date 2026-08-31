"""Identity attribution for structured tool and skill activity."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.db import (
    OrganizationApiKey,
    RoutingRequest,
    RoutingToolSkillEvent,
    User,
)

from .query import ActivityCriteria
from .sql import activity_identity_api_key, activity_identity_key
from .tool_skill_grouping import (
    skill_file_read_count,
    tool_skill_event_types,
    tool_skill_group_column,
    tool_skill_usage_count,
)
from .tool_skill_types import (
    RoutingToolSkillIdentity,
    RoutingToolSkillIdentityApiKey,
    RoutingToolSkillTopIdentity,
    ToolSkillMode,
)


@dataclass(frozen=True, slots=True)
class _ToolSkillIdentityRow:
    capability_id: str | None
    attributed_user_id: str | None
    identity_api_key_id: str | None
    api_key_id: str | None
    uses: int
    file_reads: int
    latest_at: datetime


async def load_tool_skill_item_identities(
    session: AsyncSession,
    *,
    organization_id: str,
    criteria: ActivityCriteria,
    mode: ToolSkillMode,
    capability_ids: tuple[str, ...],
) -> dict[str, tuple[RoutingToolSkillTopIdentity, ...]]:
    if not capability_ids:
        return {}
    group_column = tool_skill_group_column(mode)
    identity_api_key = activity_identity_api_key()
    result_rows = (
        await session.execute(
            select(
                group_column.label("capability_id"),
                RoutingRequest.attributed_user_id,
                identity_api_key.label("identity_api_key_id"),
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
                group_column.in_(capability_ids),
            )
            .group_by(
                group_column,
                RoutingRequest.attributed_user_id,
                identity_api_key,
            )
        )
    ).all()
    rows = [
        _ToolSkillIdentityRow(
            capability_id=(
                str(row.capability_id) if row.capability_id is not None else None
            ),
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
            api_key_id=None,
            uses=int(row.uses or 0),
            file_reads=int(row.file_reads or 0),
            latest_at=row.latest_at,
        )
        for row in result_rows
    ]
    users, api_keys = await _identity_records(session, organization_id, rows)
    grouped: dict[str, list[tuple[RoutingToolSkillTopIdentity, datetime]]] = (
        defaultdict(list)
    )
    for row in rows:
        if row.capability_id is None:
            raise RuntimeError(
                "Tool or skill identity query returned a missing capability ID."
            )
        identity = _summary_identity(row, users, api_keys)
        grouped[row.capability_id].append((identity, row.latest_at))
    return {
        capability_id: tuple(
            item[0]
            for item in sorted(
                values,
                key=lambda item: (
                    -(item[0].uses + item[0].file_reads),
                    -item[0].uses,
                    -_timestamp(item[1]),
                    item[0].name.casefold(),
                    item[0].id,
                ),
            )
        )
        for capability_id, values in grouped.items()
    }


async def load_tool_skill_detail_identities(
    session: AsyncSession,
    *,
    organization_id: str,
    criteria: ActivityCriteria,
    mode: ToolSkillMode,
    capability_id: str,
) -> tuple[RoutingToolSkillIdentity, ...]:
    group_column = tool_skill_group_column(mode)
    identity_api_key = activity_identity_api_key()
    result_rows = (
        await session.execute(
            select(
                RoutingRequest.attributed_user_id,
                identity_api_key.label("identity_api_key_id"),
                RoutingRequest.api_key_id,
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
            .group_by(
                RoutingRequest.attributed_user_id,
                identity_api_key,
                RoutingRequest.api_key_id,
            )
        )
    ).all()
    rows = [
        _ToolSkillIdentityRow(
            capability_id=None,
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
            api_key_id=(str(row.api_key_id) if row.api_key_id is not None else None),
            uses=int(row.uses or 0),
            file_reads=int(row.file_reads or 0),
            latest_at=row.latest_at,
        )
        for row in result_rows
    ]
    users, api_keys = await _identity_records(session, organization_id, rows)
    grouped: dict[tuple[str, str | None], list[_ToolSkillIdentityRow]] = defaultdict(
        list
    )
    for row in rows:
        grouped[
            activity_identity_key(
                row.attributed_user_id,
                row.identity_api_key_id,
            )
        ].append(row)

    identities: list[RoutingToolSkillIdentity] = []
    for identity_rows in grouped.values():
        summary = _summary_identity(identity_rows[0], users, api_keys)
        key_breakdown = tuple(
            RoutingToolSkillIdentityApiKey(
                id=row.api_key_id,
                label=api_keys[row.api_key_id].label,
                key_prefix=api_keys[row.api_key_id].key_prefix,
                uses=row.uses,
                file_reads=row.file_reads,
            )
            for row in sorted(
                (
                    row
                    for row in identity_rows
                    if row.api_key_id is not None and row.api_key_id in api_keys
                ),
                key=lambda row: (
                    -(row.uses + row.file_reads),
                    -row.uses,
                    api_keys[row.api_key_id].label.casefold(),
                    row.api_key_id,
                ),
            )
        )
        identities.append(
            RoutingToolSkillIdentity(
                id=summary.id,
                identity_type=summary.identity_type,
                name=summary.name,
                detail=summary.detail,
                uses=sum(row.uses for row in identity_rows),
                file_reads=sum(row.file_reads for row in identity_rows),
                latest_at=max(row.latest_at for row in identity_rows),
                api_keys=key_breakdown,
            )
        )
    return tuple(
        sorted(
            identities,
            key=lambda identity: (
                -(identity.uses + identity.file_reads),
                -identity.uses,
                -_timestamp(identity.latest_at),
                identity.name.casefold(),
                identity.id,
            ),
        )
    )


def tool_skill_top_identity(
    identity: RoutingToolSkillIdentity,
) -> RoutingToolSkillTopIdentity:
    return RoutingToolSkillTopIdentity(
        id=identity.id,
        identity_type=identity.identity_type,
        name=identity.name,
        detail=identity.detail,
        uses=identity.uses,
        file_reads=identity.file_reads,
    )


async def _identity_records(
    session: AsyncSession,
    organization_id: str,
    rows: Sequence[_ToolSkillIdentityRow],
) -> tuple[dict[str, User], dict[str, OrganizationApiKey]]:
    user_ids = {
        str(row.attributed_user_id)
        for row in rows
        if row.attributed_user_id is not None
    }
    api_key_ids = {
        str(api_key_id)
        for row in rows
        for api_key_id in (row.identity_api_key_id, row.api_key_id)
        if api_key_id is not None
    }
    users = (
        {
            user.id: user
            for user in (
                await session.execute(select(User).where(User.id.in_(user_ids)))
            ).scalars()
        }
        if user_ids
        else {}
    )
    api_keys = (
        {
            api_key.id: api_key
            for api_key in (
                await session.execute(
                    select(OrganizationApiKey).where(
                        OrganizationApiKey.organization_id == organization_id,
                        OrganizationApiKey.id.in_(api_key_ids),
                    )
                )
            ).scalars()
        }
        if api_key_ids
        else {}
    )
    return users, api_keys


def _summary_identity(
    row: _ToolSkillIdentityRow,
    users: dict[str, User],
    api_keys: dict[str, OrganizationApiKey],
) -> RoutingToolSkillTopIdentity:
    user_id = (
        str(row.attributed_user_id) if row.attributed_user_id is not None else None
    )
    api_key_id = (
        str(row.identity_api_key_id) if row.identity_api_key_id is not None else None
    )
    user = users.get(user_id) if user_id else None
    api_key = api_keys.get(api_key_id) if api_key_id else None
    if user_id is not None:
        return RoutingToolSkillTopIdentity(
            id=f"person:{user_id}",
            identity_type="person",
            name=(user.display_name or user.email) if user else "Deleted User",
            detail=user.email if user else "User No Longer Available",
            uses=row.uses,
            file_reads=row.file_reads,
        )
    if api_key_id is not None:
        return RoutingToolSkillTopIdentity(
            id=f"key:{api_key_id}",
            identity_type="api_key",
            name=api_key.label if api_key else "Deleted API Key",
            detail=(
                f"{api_key.key_prefix}… · Shared / Unassigned"
                if api_key
                else "API Key No Longer Available"
            ),
            uses=row.uses,
            file_reads=row.file_reads,
        )
    return RoutingToolSkillTopIdentity(
        id="unattributed",
        identity_type="api_key",
        name="Unattributed",
        detail="No API Key Attribution",
        uses=row.uses,
        file_reads=row.file_reads,
    )


def _timestamp(value: datetime) -> float:
    return value.replace(tzinfo=value.tzinfo or UTC).timestamp()
