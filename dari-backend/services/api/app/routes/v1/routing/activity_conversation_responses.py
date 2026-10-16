"""Response serialization for inferred routed conversations."""

from __future__ import annotations

from typing import Literal

from agent_host.application import (
    RoutingConversationDetail,
    RoutingConversationPage,
    RoutingConversationStep,
)
from agent_host.contracts import (
    RoutingContextRunSummaryResponseBody,
    RoutingConversationResponseBody,
    RoutingConversationStepResponseBody,
    RoutingConversationSummaryResponseBody,
    RoutingConversationsResponseBody,
)

from agent_host.contracts.routing_conversation_api import (
    RoutingConversationStreamResponseBody,
)

from app.routes.v1.routing.activity_tool_responses import tool_exchange_response


def conversation_page_response(
    page: RoutingConversationPage,
) -> RoutingConversationsResponseBody:
    return RoutingConversationsResponseBody(
        conversations=[
            RoutingConversationSummaryResponseBody.model_validate(
                item,
                from_attributes=True,
            )
            for item in page.conversations
        ],
        conversation_count=page.conversation_count,
        model_switches=page.model_switches,
        conversations_with_model_switches=page.conversations_with_model_switches,
        limit=page.limit,
        offset=page.offset,
        next_offset=page.next_offset,
    )


def conversation_detail_response(
    detail: RoutingConversationDetail,
    *,
    organization_id: str,
) -> RoutingConversationResponseBody:
    return RoutingConversationResponseBody(
        conversation=RoutingConversationSummaryResponseBody.model_validate(
            detail.conversation,
            from_attributes=True,
        ),
        streams=[
            RoutingConversationStreamResponseBody.model_validate(
                stream, from_attributes=True
            )
            for stream in detail.streams
        ],
        filtered_model_steps=detail.filtered_model_steps,
        focused_request_class=detail.focused_request_class,
        focused_agent_id=detail.focused_agent_id,
        context_runs=[
            RoutingContextRunSummaryResponseBody.model_validate(
                run,
                from_attributes=True,
            )
            for run in detail.context_runs
        ],
        steps=[
            conversation_step_response(
                step,
                organization_id=organization_id,
            )
            for step in detail.steps
        ],
        tool_exchanges=[
            tool_exchange_response(exchange) for exchange in detail.tool_exchanges
        ],
        tool_exchanges_truncated=detail.tool_exchanges_truncated,
        limit=detail.limit,
        offset=detail.offset,
        has_more=detail.has_more,
        next_offset=detail.next_offset,
    )


def conversation_step_response(
    step: RoutingConversationStep,
    *,
    organization_id: str,
) -> RoutingConversationStepResponseBody:
    body = RoutingConversationStepResponseBody.model_validate(
        step,
        from_attributes=True,
    )
    updates: dict[str, str] = {}
    if step.client_request_available:
        updates["client_request_url"] = activity_payload_url(
            organization_id,
            step.id,
            "client-request",
        )
    if step.client_response_available:
        updates["client_response_url"] = activity_payload_url(
            organization_id,
            step.id,
            "client-response",
        )
    if step.selector_output_available:
        updates["selector_output_url"] = activity_payload_url(
            organization_id,
            step.id,
            "selector-output",
        )
    return body.model_copy(update=updates) if updates else body


def activity_payload_url(
    organization_id: str,
    request_id: str,
    payload_name: Literal["client-request", "client-response", "selector-output"],
) -> str:
    return (
        f"/v1/organizations/{organization_id}/routing/activity/requests/"
        f"{request_id}/{payload_name}"
    )
