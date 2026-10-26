from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from agent_host.application import (
    OrganizationPermissionError,
    RoutingContextRunSummary,
    RoutingConversationDetail,
    RoutingConversationPage,
    RoutingConversationRoute,
    RoutingConversationSkillEvent,
    RoutingConversationStep,
    RoutingConversationSummary,
    RoutingMatchedToolExchange,
)
from app.dependencies import OrganizationRouteAuthContext
from app.routes.v1.routing import activity_conversations as activity_views
from app.routes.v1.routing.activity_common import ActivityQuery
from tests.helpers import build_test_client

NOW = datetime(2026, 7, 20, tzinfo=UTC)


def _detail(**overrides: Any) -> RoutingConversationDetail:
    defaults: dict[str, Any] = dict(
        conversation=_summary(),
        context_runs=(
            RoutingContextRunSummary(
                context_run_ref="rreq_1",
                conversation_id="conversation_1",
                first_at=NOW,
                last_at=NOW + timedelta(seconds=10),
                model_steps=2,
                model_path=("openai/gpt-5.6-sol", "anthropic/claude-fable-5"),
                route_path=(
                    RoutingConversationRoute(
                        model="openai/gpt-5.6-sol", thinking_level="high"
                    ),
                    RoutingConversationRoute(
                        model="anthropic/claude-fable-5", thinking_level=None
                    ),
                ),
            ),
        ),
        steps=(_step(),),
        limit=25,
        offset=0,
        has_more=False,
        next_offset=None,
    )
    defaults.update(overrides)
    return RoutingConversationDetail(**defaults)


class FakeConversationService:
    def __init__(self, result: Any = None, exc: Exception | None = None) -> None:
        self.result = result
        self.exc = exc
        self.calls: list[dict[str, Any]] = []

    async def list_conversations(self, *args: Any, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        if self.exc is not None:
            raise self.exc
        return self.result

    async def get_conversation(self, *args: Any, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        if self.exc is not None:
            raise self.exc
        return self.result

    async def get_request_payload(self, *args: Any, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        if self.exc is not None:
            raise self.exc
        return self.result


def _org_context() -> OrganizationRouteAuthContext:
    return OrganizationRouteAuthContext(organization_id="org_123", user_id="usr_123")


def _activity_query(*, filtered: bool = True) -> ActivityQuery:
    return ActivityQuery(
        start=NOW,
        end=NOW + timedelta(days=1),
        router_id="rtr_123" if filtered else None,
        api_key_ids=("oak_123",) if filtered else (),
        user_ids=("usr_123",) if filtered else (),
        models=("openai/gpt-5.6-sol",) if filtered else (),
        provider="openai" if filtered else None,
        status="completed" if filtered else None,
        key_source="subscription" if filtered else None,
    )


def _summary() -> RoutingConversationSummary:
    return RoutingConversationSummary(
        conversation_ref="rreq_1",
        conversation_id="conversation_1",
        agent_session_id="session_1",
        context_runs=1,
        source_protocol="openai_chat",
        title="Review Routing Activity",
        router_id="rtr_1",
        router_name="Primary Router",
        api_key_id="oak_1",
        api_key_label="Ada Key",
        api_key_prefix="dari_example",
        attributed_user_id="usr_123",
        attributed_user_name="Ada",
        attributed_user_email="ada@example.test",
        first_at=NOW,
        last_at=NOW + timedelta(seconds=10),
        messages_sent=1,
        model_steps=2,
        model_switches=1,
        model_path=("openai/gpt-5.6-sol", "anthropic/claude-fable-5"),
        provider_path=("openai", "anthropic"),
        provider_total_tokens=500,
        provider_spend_usd="0.004",
        priced_model_steps=2,
        unpriced_model_steps=0,
        has_error=False,
        has_aborted=False,
        terminal_status="completed",
        retention="retained",
    )


def _step() -> RoutingConversationStep:
    return RoutingConversationStep(
        id="rreq_1",
        conversation_id="conversation_1",
        source_protocol="openai_chat",
        request_kind="user_message",
        status="completed",
        error_code=None,
        error_message=None,
        selected_model="openai/gpt-5.6-sol",
        selected_reasoning_effort="medium",
        selected_provider="openai",
        provider_input_tokens=100,
        provider_cache_read_tokens=300,
        provider_cache_write_tokens=0,
        provider_output_tokens=100,
        provider_total_tokens=500,
        provider_spend_usd="0.004",
        provider_pricing_known=True,
        selector_latency_ms=10,
        provider_latency_ms=100,
        total_latency_ms=110,
        message_count=1,
        has_declared_tools=True,
        received_at=NOW,
        completed_at=NOW + timedelta(milliseconds=110),
        zdr=False,
        decision_source="selector",
        selector_reason="Policy leased openai/gpt-5.6-sol/medium for 5 turns.",
        selector_policy_bypassed=False,
        selector_selected_model="openai/gpt-5.6-sol",
        selector_selected_reasoning_effort="medium",
        selector_lease_turns=5,
        client_request_available=True,
        client_response_available=True,
        selector_output_available=True,
        client_request_format="chat_projection_v1",
        client_response_format="openai_chat",
        skill_events=(
            RoutingConversationSkillEvent(
                event_type="skill_use",
                capability_id="unattributed:name:openai-docs",
                observed_name="openai-docs",
                skill_version=None,
                evidence_source="skill_command_expansion",
            ),
        ),
    )


@pytest.mark.asyncio
async def test_conversation_list_maps_filters_and_search() -> None:
    service = FakeConversationService(
        result=RoutingConversationPage(
            conversations=(_summary(),),
            conversation_count=1,
            model_switches=1,
            conversations_with_model_switches=1,
            limit=20,
            offset=0,
            next_offset=None,
        )
    )
    response = await activity_views.list_routing_conversations(
        source_scope="openai_responses,anthropic_messages",
        search="Ada",
        query=_activity_query(),
        sort_by="model_switches",
        sort_direction="desc",
        limit=20,
        offset=0,
        session=object(),
        org=_org_context(),
        service=service,
    )

    filters = service.calls[0]["filters"]
    assert filters.router_id == "rtr_123"
    assert filters.source_protocols == (
        "openai_responses",
        "anthropic_messages",
    )
    assert filters.user_ids == ("usr_123",)
    assert filters.api_key_ids == ("oak_123",)
    assert filters.models == ("openai/gpt-5.6-sol",)
    assert filters.provider == "openai"
    assert filters.status == "completed"
    assert filters.search == "Ada"
    assert filters.sort_by == "model_switches"
    assert response.conversations[0].model_switches == 1
    assert response.model_switches == 1


@pytest.mark.asyncio
async def test_conversation_list_defaults_to_all_supported_protocols() -> None:
    service = FakeConversationService(
        result=RoutingConversationPage(
            conversations=(),
            conversation_count=0,
            model_switches=0,
            conversations_with_model_switches=0,
            limit=20,
            offset=0,
            next_offset=None,
        )
    )

    await activity_views.list_routing_conversations(
        source_scope=None,
        search="",
        query=_activity_query(filtered=False),
        sort_by="last_active",
        sort_direction="desc",
        limit=20,
        offset=0,
        session=object(),
        org=_org_context(),
        service=service,
    )

    assert service.calls[0]["filters"].source_protocols == (
        "openai_chat",
        "openai_responses",
        "anthropic_messages",
    )


@pytest.mark.asyncio
async def test_conversation_detail_maps_lazy_content_urls() -> None:
    service = FakeConversationService(
        result=_detail(
            tool_exchanges=(
                RoutingMatchedToolExchange(
                    state="matched",
                    tool_call_id="call_1",
                    capability_id="bash",
                    observed_name="Bash",
                    source_protocol="openai_chat",
                    router_id="rtr_1",
                    api_key_id="oak_1",
                    call_event_id="event_1",
                    call_request_id="rreq_1",
                    call_received_at=NOW,
                    call_completed_at=NOW + timedelta(milliseconds=100),
                    result_observation_id="result_1",
                    result_request_id="rreq_2",
                    result_observed_at=NOW + timedelta(milliseconds=250),
                    result_turnaround_ms=150,
                ),
            ),
            tool_exchanges_truncated=True,
        ),
    )
    response = await activity_views.get_routing_conversation(
        conversation_ref="rreq_1",
        session=object(),
        org=_org_context(),
        service=service,
    )

    assert response.conversation.agent_session_id == "session_1"
    assert response.conversation.context_runs == 1
    assert response.context_runs[0].context_run_ref == "rreq_1"
    assert response.context_runs[0].conversation_id == "conversation_1"
    assert [
        (route.model, route.thinking_level)
        for route in response.context_runs[0].route_path
    ] == [("openai/gpt-5.6-sol", "high"), ("anthropic/claude-fable-5", None)]
    assert response.steps[0].conversation_id == "conversation_1"
    assert response.steps[0].client_request_url.endswith("/client-request")
    assert response.steps[0].selector_output_url.endswith("/selector-output")
    assert response.steps[0].decision_source == "selector"
    assert response.steps[0].selector_policy_bypassed is False
    assert response.steps[0].selected_reasoning_effort == "medium"
    assert response.steps[0].selector_selected_model == "openai/gpt-5.6-sol"
    assert response.steps[0].selector_selected_reasoning_effort == "medium"
    assert response.steps[0].selector_lease_turns == 5
    assert response.steps[0].client_response_url.endswith("/client-response")
    assert response.steps[0].has_declared_tools is True
    assert response.steps[0].source_protocol == "openai_chat"
    assert response.steps[0].client_request_format == "chat_projection_v1"
    assert response.steps[0].client_response_format == "openai_chat"
    assert response.steps[0].skill_events[0].observed_name == "openai-docs"
    assert response.steps[0].skill_events[0].event_type == "skill_use"
    assert response.tool_exchanges[0].state == "matched"
    assert response.tool_exchanges[0].call_request_id == "rreq_1"
    assert response.tool_exchanges[0].result_request_id == "rreq_2"
    assert response.tool_exchanges[0].result_turnaround_ms == 150
    assert response.tool_exchanges_truncated is True
    assert response.has_more is False
    assert response.next_offset is None
    assert response.limit == 25
    assert response.offset == 0


@pytest.mark.asyncio
async def test_conversation_detail_maps_pagination_params() -> None:
    service = FakeConversationService(
        result=_detail(
            steps=(_step(), _step()),
            limit=25,
            offset=25,
            has_more=True,
            next_offset=50,
        )
    )
    response = await activity_views.get_routing_conversation(
        conversation_ref="rreq_1",
        limit=25,
        offset=25,
        request_class="subagent",
        agent_id="agent-a",
        session=object(),
        org=_org_context(),
        service=service,
    )

    assert service.calls[0]["limit"] == 25
    assert service.calls[0]["offset"] == 25
    assert service.calls[0]["request_class"] == "subagent"
    assert service.calls[0]["agent_id"] == "agent-a"
    assert response.has_more is True
    assert response.next_offset == 50
    assert len(response.steps) == 2


@pytest.mark.asyncio
async def test_conversation_views_translate_permission_errors() -> None:
    with pytest.raises(Exception) as exc_info:
        await activity_views.list_routing_conversations(
            source_scope=None,
            search="",
            query=_activity_query(filtered=False),
            sort_by="last_active",
            sort_direction="desc",
            limit=20,
            offset=0,
            session=object(),
            org=_org_context(),
            service=FakeConversationService(
                exc=OrganizationPermissionError("admin required")
            ),
        )
    assert getattr(exc_info.value, "status_code", None) == 403


def test_conversation_list_is_wired_in_full_app() -> None:
    with build_test_client() as client:
        response = client.get(
            "/v1/organizations/current/routing/activity/conversations",
            headers={"Authorization": "Bearer platform-management-key"},
            params={
                "from": NOW.isoformat(),
                "to": (NOW + timedelta(days=1)).isoformat(),
                "user_id": "usr_missing",
            },
        )

    assert response.status_code == 200
    assert response.json()["conversations"] == []


@pytest.mark.asyncio
async def test_activity_payload_routes_stream_each_kind() -> None:
    from agent_host.application import RoutingConversationPayload

    async def _chunks(payload: bytes) -> Any:
        yield payload

    cases = [
        (
            activity_views.get_activity_request_payload,
            "client_request",
            b'{"request":1}',
            "application/json",
            "interaction_request_v1",
        ),
        (
            activity_views.get_activity_response_payload,
            "client_response",
            b'{"response":1}',
            "application/json",
            None,
        ),
        (
            activity_views.get_activity_selector_output,
            "selector_output",
            b'<think>t</think>{"action":"A"}',
            "text/plain; charset=utf-8",
            None,
        ),
    ]
    for view, kind, payload, content_type, request_format in cases:
        service = FakeConversationService(
            result=RoutingConversationPayload(
                content_type=content_type,
                chunks=_chunks(payload),
                request_format=request_format,
            )
        )
        response = await view(
            "rreq_123",
            session=object(),
            org=_org_context(),
            service=service,
        )
        assert response.media_type == content_type
        assert response.headers["cache-control"] == "no-store"
        assert response.headers.get("x-dari-request-format") == request_format
        assert b"".join([chunk async for chunk in response.body_iterator]) == payload
        assert service.calls[-1]["kind"] == kind

    denied = FakeConversationService(exc=OrganizationPermissionError("admin"))
    with pytest.raises(Exception) as exc_info:
        await activity_views.get_activity_selector_output(
            "rreq_123",
            session=object(),
            org=_org_context(),
            service=denied,
        )
    assert getattr(exc_info.value, "status_code", None) == 403
