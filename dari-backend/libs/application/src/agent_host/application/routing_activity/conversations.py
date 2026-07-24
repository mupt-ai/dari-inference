"""Authorized conversation reads over persisted Chat Completions activity."""

from __future__ import annotations

from collections.abc import AsyncIterator

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.db import ModelRouter, RoutingRequest
from agent_host.execution import ObjectStore

from ..errors import OrganizationNotFoundError
from ..organizations import _require_admin_membership
from .conversation_query import (
    group_condition,
    load_conversation_group_page,
    load_conversation_group_records,
    load_conversation_titles,
    load_conversation_totals,
    record_group_key,
    records_by_group,
    validated_conversation_filters,
)
from .conversation_records import (
    conversation_step,
    conversation_summary,
    load_conversation_entity_maps,
)
from .conversation_types import (
    CONVERSATION_DETAIL_MAX_STEPS,
    PayloadKind,
    RoutingConversationDetail,
    RoutingConversationFilters,
    RoutingConversationPage,
    RoutingConversationPayload,
)
from .query import ACTIVITY_SOURCE_PROTOCOL


class RoutingConversationService:
    """Read organization-scoped conversation metadata and retained payloads."""

    def __init__(self, *, object_store: ObjectStore | None = None) -> None:
        self._object_store = object_store

    async def list_conversations(
        self,
        session: AsyncSession,
        organization_id: str,
        *,
        user_id: str,
        filters: RoutingConversationFilters,
    ) -> RoutingConversationPage:
        await _require_admin_membership(
            session,
            organization_id=organization_id,
            user_id=user_id,
        )
        normalized = validated_conversation_filters(filters)
        group_rows = await load_conversation_group_page(
            session,
            organization_id=organization_id,
            filters=normalized,
        )
        totals = await load_conversation_totals(
            session,
            organization_id=organization_id,
            filters=normalized,
        )
        visible_groups = group_rows[: normalized.limit]
        keys = tuple(visible_groups)
        records = await load_conversation_group_records(
            session,
            organization_id=organization_id,
            filters=normalized,
            keys=keys,
        )
        titles = await load_conversation_titles(
            session,
            organization_id=organization_id,
            keys=keys,
        )
        entities = await load_conversation_entity_maps(session, records)
        grouped_records = records_by_group(records)
        summaries = tuple(
            conversation_summary(
                grouped_records[key],
                entities=entities,
                title=titles.get(key),
            )
            for key in keys
        )
        return RoutingConversationPage(
            conversations=summaries,
            conversation_count=totals.conversation_count,
            model_switches=totals.model_switches,
            conversations_with_model_switches=(
                totals.conversations_with_model_switches
            ),
            limit=normalized.limit,
            offset=normalized.offset,
            next_offset=(
                normalized.offset + normalized.limit
                if len(group_rows) > normalized.limit
                else None
            ),
        )

    async def get_conversation(
        self,
        session: AsyncSession,
        organization_id: str,
        conversation_ref: str,
        *,
        user_id: str,
    ) -> RoutingConversationDetail:
        await _require_admin_membership(
            session,
            organization_id=organization_id,
            user_id=user_id,
        )
        reference = await session.get(RoutingRequest, conversation_ref)
        if (
            reference is None
            or reference.organization_id != organization_id
            or reference.source_protocol != ACTIVITY_SOURCE_PROTOCOL
        ):
            raise OrganizationNotFoundError(
                f"Unknown routing conversation {conversation_ref!r}."
            )
        key = record_group_key(reference)
        result = await session.execute(
            select(RoutingRequest)
            .where(
                RoutingRequest.organization_id == organization_id,
                RoutingRequest.source_protocol == ACTIVITY_SOURCE_PROTOCOL,
                group_condition(key),
            )
            .order_by(RoutingRequest.received_at, RoutingRequest.id)
        )
        all_records = list(result.scalars())
        records = all_records[:CONVERSATION_DETAIL_MAX_STEPS]
        if not records:
            raise OrganizationNotFoundError(
                f"Unknown routing conversation {conversation_ref!r}."
            )
        entities = await load_conversation_entity_maps(session, records)
        router = entities.routers.get(reference.router_id)
        current_router_zdr = bool(router and router.zdr)
        return RoutingConversationDetail(
            conversation=conversation_summary(all_records, entities=entities),
            steps=tuple(
                conversation_step(record, current_router_zdr=current_router_zdr)
                for record in records
            ),
            truncated=len(all_records) > CONVERSATION_DETAIL_MAX_STEPS,
        )

    async def get_request_payload(
        self,
        session: AsyncSession,
        organization_id: str,
        request_id: str,
        *,
        user_id: str,
        kind: PayloadKind,
    ) -> RoutingConversationPayload:
        await _require_admin_membership(
            session,
            organization_id=organization_id,
            user_id=user_id,
        )
        record = await session.get(RoutingRequest, request_id)
        if (
            record is None
            or record.organization_id != organization_id
            or record.source_protocol != ACTIVITY_SOURCE_PROTOCOL
        ):
            raise OrganizationNotFoundError(f"Unknown routing request {request_id!r}.")
        router = (
            await session.get(ModelRouter, record.router_id)
            if record.router_id is not None
            else None
        )
        object_key = (
            record.request_blob_key
            if kind == "client_request"
            else record.response_blob_key
        )
        if (
            record.zdr
            or bool(router and router.zdr)
            or record.blob_bucket is None
            or object_key is None
        ):
            raise OrganizationNotFoundError(
                f"No {kind.replace('_', ' ')} payload is stored for this routing request."
            )
        if self._object_store is None:
            raise RuntimeError(
                "Object store is not configured for routing conversation payloads."
            )
        chunks = self._object_store.read_object_chunks(
            bucket=record.blob_bucket,
            object_key=object_key,
        )
        try:
            first_chunk: bytes | None = await anext(chunks)
        except StopAsyncIteration:
            first_chunk = None
        except FileNotFoundError as exc:
            raise OrganizationNotFoundError(
                f"No {kind.replace('_', ' ')} payload is stored for this routing request."
            ) from exc
        return RoutingConversationPayload(
            content_type="application/json",
            chunks=_prepend_chunk(first_chunk, chunks),
        )


async def _prepend_chunk(
    first: bytes | None,
    rest: AsyncIterator[bytes],
) -> AsyncIterator[bytes]:
    if first is not None:
        yield first
    async for chunk in rest:
        yield chunk
