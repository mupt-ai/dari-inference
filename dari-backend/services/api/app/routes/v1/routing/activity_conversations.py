"""Conversation and retained-payload routing activity routes."""

from __future__ import annotations

from agent_host.contracts.routing_observability_api import AgentRequestClass

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.responses import StreamingResponse

from agent_host.application import (
    CONVERSATION_DETAIL_DEFAULT_LIMIT,
    CONVERSATION_DETAIL_MAX_LIMIT,
    CONVERSATIONS_DEFAULT_LIMIT,
    CONVERSATIONS_MAX_LIMIT,
    SUPPORTED_ACTIVITY_SOURCE_PROTOCOLS,
    RoutingConversationService,
)
from agent_host.contracts import (
    RoutingConversationResponseBody,
    RoutingConversationsResponseBody,
)
from app.dependencies import (
    OrganizationRouteAuthContext,
    get_conversation_reader_auth_context,
    get_db_session,
    get_routing_conversation_service,
)
from app.routes.v1.routing.activity_common import (
    ActivityQuery,
    activity_error_boundary,
    activity_source_protocols,
    get_activity_query,
)
from app.routes.v1.routing.activity_conversation_responses import (
    conversation_detail_response,
    conversation_page_response,
)

router = APIRouter()


@router.get("/conversations", response_model=RoutingConversationsResponseBody)
async def list_routing_conversations(
    source_scope: Annotated[str | None, Query(max_length=128)] = None,
    search: str = Query(default="", max_length=200),
    sort_by: Literal[
        "last_active",
        "messages",
        "model_steps",
        "model_switches",
        "spend",
        "tokens",
    ] = Query(default="last_active"),
    sort_direction: Literal["asc", "desc"] = Query(default="desc"),
    limit: int = Query(
        default=CONVERSATIONS_DEFAULT_LIMIT,
        ge=1,
        le=CONVERSATIONS_MAX_LIMIT,
    ),
    offset: int = Query(default=0, ge=0),
    query: ActivityQuery = Depends(get_activity_query),
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_conversation_reader_auth_context),
    service: RoutingConversationService = Depends(get_routing_conversation_service),
) -> RoutingConversationsResponseBody:
    with activity_error_boundary():
        selected_protocols = activity_source_protocols(
            source_scope,
            default=SUPPORTED_ACTIVITY_SOURCE_PROTOCOLS,
        )
        page = await service.list_conversations(
            session,
            org.organization_id,
            user_id=org.user_id,
            own_only=org.own_conversations_only,
            filters=query.conversation_filters(
                source_protocols=selected_protocols,
                search=search,
                sort_by=sort_by,
                sort_direction=sort_direction,
                limit=limit,
                offset=offset,
            ),
        )
    return conversation_page_response(page)


@router.get(
    "/conversations/{conversation_ref}",
    response_model=RoutingConversationResponseBody,
)
async def get_routing_conversation(
    conversation_ref: str,
    limit: int = Query(
        default=CONVERSATION_DETAIL_DEFAULT_LIMIT,
        ge=1,
        le=CONVERSATION_DETAIL_MAX_LIMIT,
    ),
    offset: int = Query(default=0, ge=0),
    request_class: AgentRequestClass | None = Query(default=None),
    agent_id: str | None = Query(default=None, min_length=1, max_length=200),
    focus_step_id: str | None = Query(default=None, min_length=1, max_length=200),
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_conversation_reader_auth_context),
    service: RoutingConversationService = Depends(get_routing_conversation_service),
) -> RoutingConversationResponseBody:
    with activity_error_boundary():
        detail = await service.get_conversation(
            session,
            org.organization_id,
            conversation_ref,
            user_id=org.user_id,
            own_only=org.own_conversations_only,
            limit=limit,
            offset=offset,
            request_class=request_class,
            agent_id=agent_id,
            focus_step_id=focus_step_id,
        )
    return conversation_detail_response(
        detail,
        organization_id=org.organization_id,
    )


@router.get("/requests/{request_id}/client-request")
async def get_activity_request_payload(
    request_id: str,
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_conversation_reader_auth_context),
    service: RoutingConversationService = Depends(get_routing_conversation_service),
) -> StreamingResponse:
    return await payload_response(
        request_id=request_id,
        kind="client_request",
        session=session,
        org=org,
        service=service,
    )


@router.get("/requests/{request_id}/selector-output")
async def get_activity_selector_output(
    request_id: str,
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_conversation_reader_auth_context),
    service: RoutingConversationService = Depends(get_routing_conversation_service),
) -> StreamingResponse:
    return await payload_response(
        request_id=request_id,
        kind="selector_output",
        session=session,
        org=org,
        service=service,
    )


@router.get("/requests/{request_id}/client-response")
async def get_activity_response_payload(
    request_id: str,
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_conversation_reader_auth_context),
    service: RoutingConversationService = Depends(get_routing_conversation_service),
) -> StreamingResponse:
    return await payload_response(
        request_id=request_id,
        kind="client_response",
        session=session,
        org=org,
        service=service,
    )


async def payload_response(
    *,
    request_id: str,
    kind: Literal["client_request", "client_response", "selector_output"],
    session: AsyncSession,
    org: OrganizationRouteAuthContext,
    service: RoutingConversationService,
) -> StreamingResponse:
    with activity_error_boundary():
        payload = await service.get_request_payload(
            session,
            org.organization_id,
            request_id,
            user_id=org.user_id,
            own_only=org.own_conversations_only,
            kind=kind,
        )
    return StreamingResponse(
        payload.chunks,
        media_type=payload.content_type,
        headers={
            "Cache-Control": "no-store",
            **(
                {"X-Dari-Request-Format": payload.request_format}
                if payload.request_format is not None
                else {}
            ),
        },
    )
