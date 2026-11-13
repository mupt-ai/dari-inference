"""Authorized conversation reads over protocol-scoped routing activity."""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.db import RoutingRequest
from agent_host.contracts.routing_observability_api import AgentRequestClass
from agent_host.execution import ObjectStore

from ..errors import OrganizationNotFoundError
from ..organizations import _require_admin_membership, _require_membership
from .conversation_query import (
    group_condition,
    load_conversation_group_page,
    load_conversation_group_records,
    load_conversation_skill_events,
    load_conversation_titles,
    record_group_key,
    records_by_group,
    validated_conversation_filters,
)
from .conversation_records import (
    consecutive_path,
    consecutive_route_path,
    conversation_step,
    conversation_summary,
    load_conversation_entity_maps,
    request_agent_context,
)
from ..routing_request_blobs import routing_request_blob_format
from .conversation_types import (
    CONVERSATION_DETAIL_DEFAULT_LIMIT,
    CONVERSATION_DETAIL_MAX_LIMIT,
    PayloadKind,
    RoutingContextRunSummary,
    RoutingConversationStream,
    RoutingConversationDetail,
    RoutingConversationFilters,
    RoutingConversationPage,
    RoutingConversationPayload,
)
from .query import (
    SUPPORTED_ACTIVITY_SOURCE_PROTOCOLS,
    RoutingActivityModelsFilters,
)
from .tool_exchange_types import (
    TOOL_EXCHANGE_MAX_LIMIT,
    RoutingToolExchangePage,
    RoutingToolExchangeQuery,
)
from .tool_exchanges import load_tool_exchanges


class RoutingConversationService:
    """Read organization-scoped conversation metadata and retained payloads.

    Admins read every conversation in the organization. With ``own_only``
    (a dreamer key), any member reads only conversations attributed to them.
    """

    def __init__(self, *, object_store: ObjectStore | None = None) -> None:
        self._object_store = object_store

    async def list_conversations(
        self,
        session: AsyncSession,
        organization_id: str,
        *,
        user_id: str,
        filters: RoutingConversationFilters,
        own_only: bool = False,
    ) -> RoutingConversationPage:
        await _require_reader(session, organization_id, user_id, own_only=own_only)
        if own_only:
            # Identity filters are OR'd together, so a key filter would widen
            # the read past the caller's own conversations.
            filters = replace(filters, user_ids=(user_id,), user_id=None, api_key_ids=(), api_key_id=None)
        normalized = validated_conversation_filters(filters)
        group_page = await load_conversation_group_page(
            session,
            organization_id=organization_id,
            filters=normalized,
        )
        group_rows = group_page.groups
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
                model_switches=group_page.model_switches.get(key, 0),
            )
            for key in keys
        )
        return RoutingConversationPage(
            conversations=summaries,
            conversation_count=group_page.totals.conversation_count,
            model_switches=group_page.totals.model_switches,
            conversations_with_model_switches=(
                group_page.totals.conversations_with_model_switches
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
        limit: int = CONVERSATION_DETAIL_DEFAULT_LIMIT,
        offset: int = 0,
        request_class: AgentRequestClass | None = None,
        agent_id: str | None = None,
        focus_step_id: str | None = None,
        own_only: bool = False,
    ) -> RoutingConversationDetail:
        await _require_reader(session, organization_id, user_id, own_only=own_only)
        if not 1 <= limit <= CONVERSATION_DETAIL_MAX_LIMIT:
            raise ValueError(
                f"Conversation detail limit must be between 1 and "
                f"{CONVERSATION_DETAIL_MAX_LIMIT}."
            )
        if offset < 0:
            raise ValueError("Conversation detail offset must be non-negative.")
        # A reference is any step's row id, or its gateway request id, which
        # coding-agent status lines link to.
        reference = await session.get(
            RoutingRequest, conversation_ref
        ) or await session.scalar(
            select(RoutingRequest).where(
                RoutingRequest.organization_id == organization_id,
                RoutingRequest.request_id == conversation_ref,
            )
        )
        if (
            reference is None
            or reference.organization_id != organization_id
            or reference.source_protocol not in SUPPORTED_ACTIVITY_SOURCE_PROTOCOLS
            or (own_only and reference.attributed_user_id != user_id)
        ):
            raise OrganizationNotFoundError(
                f"Unknown routing conversation {conversation_ref!r}."
            )
        key = record_group_key(reference)
        result = await session.execute(
            select(RoutingRequest)
            .where(
                RoutingRequest.organization_id == organization_id,
                RoutingRequest.source_protocol == reference.source_protocol,
                group_condition(key),
            )
            .order_by(RoutingRequest.received_at, RoutingRequest.id)
        )
        all_records = [
            record
            for record in result.scalars()
            if not own_only or record.attributed_user_id == user_id
        ]
        if not all_records:
            raise OrganizationNotFoundError(
                f"Unknown routing conversation {conversation_ref!r}."
            )
        # The summary describes the complete conversation (every retained
        # model step), independent of the loaded page.
        entities = await load_conversation_entity_maps(session, all_records)
        router = entities.routers.get(reference.router_id)
        current_router_zdr = bool(router and router.zdr)
        stream_records: OrderedDict[
            tuple[AgentRequestClass, str | None], list[RoutingRequest]
        ] = OrderedDict()
        for record in all_records:
            context = request_agent_context(record)
            stream_records.setdefault(
                (context.requestClass, context.agentId), []
            ).append(record)
        focused_context = None
        if focus_step_id is not None:
            focused_record = next(
                (record for record in all_records if record.id == focus_step_id), None
            )
            if focused_record is None:
                raise OrganizationNotFoundError("Unknown step in this conversation.")
            focused_context = request_agent_context(focused_record)
            request_class = focused_context.requestClass
            agent_id = focused_context.agentId
        filtered_records = [
            record
            for record in all_records
            if (
                request_class is None
                or request_agent_context(record).requestClass == request_class
            )
            and (
                (agent_id is None and focused_context is None)
                or request_agent_context(record).agentId == agent_id
            )
        ]
        total_steps = len(filtered_records)
        # ``offset`` counts from the newest end so the first page is the most
        # recent model steps. The returned page stays chronological (oldest
        # -> newest within the page) to preserve transition numbering.
        end = total_steps - offset
        start = max(0, end - limit)
        page_records = filtered_records[start:end] if end > 0 else []
        skill_events = await load_conversation_skill_events(
            session,
            tuple(record.id for record in page_records),
        )
        exchanges = await _load_page_tool_exchanges(
            session,
            organization_id=organization_id,
            records=page_records,
        )
        has_more = start > 0
        run_records: OrderedDict[str, list[RoutingRequest]] = OrderedDict()
        for record in filtered_records:
            run_records.setdefault(record.conversation_id or record.id, []).append(
                record
            )
        return RoutingConversationDetail(
            conversation=conversation_summary(all_records, entities=entities),
            filtered_model_steps=total_steps,
            focused_request_class=(
                focused_context.requestClass if focused_context else None
            ),
            focused_agent_id=focused_context.agentId if focused_context else None,
            streams=tuple(
                RoutingConversationStream(
                    request_class=request_class,
                    agent_id=agent_id,
                    parent_agent_id=request_agent_context(records[0]).parentAgentId,
                    agent_type=request_agent_context(records[0]).agentType,
                    model_steps=len(records),
                    model_path=consecutive_path(
                        record.selected_model for record in records
                    ),
                    route_path=consecutive_route_path(records),
                )
                for (request_class, agent_id), records in stream_records.items()
            ),
            context_runs=tuple(
                RoutingContextRunSummary(
                    context_run_ref=records[0].id,
                    conversation_id=records[0].conversation_id or None,
                    first_at=records[0].received_at,
                    last_at=records[-1].received_at,
                    model_steps=len(records),
                    model_path=consecutive_path(
                        record.selected_model for record in records
                    ),
                    route_path=consecutive_route_path(records),
                )
                for records in run_records.values()
            ),
            steps=tuple(
                conversation_step(
                    record,
                    current_router_zdr=current_router_zdr,
                    skill_events=skill_events.get(record.id, ()),
                )
                for record in page_records
            ),
            tool_exchanges=exchanges.items,
            tool_exchanges_truncated=exchanges.next_offset is not None,
            limit=limit,
            offset=offset,
            has_more=has_more,
            next_offset=(offset + limit if has_more else None),
        )

    async def get_request_payload(
        self,
        session: AsyncSession,
        organization_id: str,
        request_id: str,
        *,
        user_id: str,
        kind: PayloadKind,
        own_only: bool = False,
    ) -> RoutingConversationPayload:
        await _require_reader(session, organization_id, user_id, own_only=own_only)
        record = await session.get(RoutingRequest, request_id)
        if (
            record is None
            or record.organization_id != organization_id
            or record.source_protocol not in SUPPORTED_ACTIVITY_SOURCE_PROTOCOLS
            or (own_only and record.attributed_user_id != user_id)
        ):
            raise OrganizationNotFoundError(f"Unknown routing request {request_id!r}.")
        object_key = (
            record.request_blob_key
            if kind == "client_request"
            else record.response_blob_key
            if kind == "client_response"
            else record.selector_output_blob_key
        )
        if record.blob_bucket is None or object_key is None:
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
            content_type=(
                "text/plain; charset=utf-8"
                if kind == "selector_output"
                else "application/json"
            ),
            chunks=_prepend_chunk(first_chunk, chunks),
            request_format=(
                routing_request_blob_format(record)
                if kind == "client_request"
                else None
            ),
        )


async def _load_page_tool_exchanges(
    session: AsyncSession,
    *,
    organization_id: str,
    records: list[RoutingRequest],
) -> RoutingToolExchangePage:
    if not records:
        return RoutingToolExchangePage(
            total_items=None,
            items=(),
            next_offset=None,
        )
    # Request-scoped exchange matching ignores this time window. A valid
    # one-second range keeps the shared filter contract intact while request
    # IDs bound both the selected calls and their correlated results.
    start = min(record.received_at for record in records)
    return await load_tool_exchanges(
        session,
        organization_id=organization_id,
        filters=RoutingActivityModelsFilters(
            start=start,
            end=start + timedelta(seconds=1),
            source_protocols=tuple(
                dict.fromkeys(record.source_protocol for record in records)
            ),
        ),
        query=RoutingToolExchangeQuery(
            request_ids=tuple(record.id for record in records),
            include_total=False,
            limit=TOOL_EXCHANGE_MAX_LIMIT,
        ),
    )


async def _prepend_chunk(
    first: bytes | None,
    rest: AsyncIterator[bytes],
) -> AsyncIterator[bytes]:
    if first is not None:
        yield first
    async for chunk in rest:
        yield chunk


async def _require_reader(
    session: AsyncSession,
    organization_id: str,
    user_id: str,
    *,
    own_only: bool,
) -> None:
    if own_only:
        await _require_membership(session, organization_id=organization_id, user_id=user_id)
    else:
        await _require_admin_membership(session, organization_id=organization_id, user_id=user_id)
