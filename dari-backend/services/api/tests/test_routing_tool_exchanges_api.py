from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from agent_host.application import (
    RoutingMatchedToolExchange,
    RoutingOrphanToolResult,
    RoutingToolExchangePage,
    RoutingUnmatchedToolCall,
)

from app.dependencies import OrganizationRouteAuthContext
from app.routes.v1.routing import activity_tools as tool_views
from app.routes.v1.routing.activity_common import ActivityQuery
from tests.helpers import build_test_client

NOW = datetime(2026, 8, 7, tzinfo=UTC)


class FakeActivityService:
    def __init__(self, result: RoutingToolExchangePage) -> None:
        self.result = result
        self.calls: list[dict[str, Any]] = []

    async def tool_exchanges(self, *args: Any, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        return self.result


def _activity_query() -> ActivityQuery:
    return ActivityQuery(
        start=NOW,
        end=NOW + timedelta(hours=1),
        router_id="rtr_123",
        api_key_ids=("oak_123",),
        user_ids=("usr_123",),
        models=("anthropic/claude-sonnet-4-6",),
        provider="anthropic",
        status="completed",
        key_source="byok",
    )


def _page() -> RoutingToolExchangePage:
    return RoutingToolExchangePage(
        total_items=3,
        next_offset=None,
        items=(
            RoutingMatchedToolExchange(
                state="matched",
                tool_call_id="toolu_read_1",
                capability_id="Read",
                observed_name="Read",
                source_protocol="anthropic_messages",
                router_id="rtr_123",
                api_key_id="oak_123",
                call_event_id="rtse_123",
                call_request_id="rreq_call",
                call_received_at=NOW,
                call_completed_at=NOW + timedelta(seconds=1),
                result_observation_id="rtrso_123",
                result_request_id="rreq_result",
                result_observed_at=NOW + timedelta(seconds=3),
                result_turnaround_ms=2000,
            ),
            RoutingUnmatchedToolCall(
                state="unmatched_call",
                tool_call_id="toolu_write_2",
                capability_id="Write",
                observed_name="Write",
                source_protocol="anthropic_messages",
                router_id="rtr_123",
                api_key_id="oak_123",
                call_event_id="rtse_456",
                call_request_id="rreq_unmatched",
                call_received_at=NOW + timedelta(seconds=4),
                call_completed_at=NOW + timedelta(seconds=5),
            ),
            RoutingOrphanToolResult(
                state="orphan_result",
                tool_call_id="toolu_unknown_3",
                source_protocol="anthropic_messages",
                router_id="rtr_123",
                api_key_id="oak_123",
                result_observation_id="rtrso_456",
                result_request_id="rreq_orphan",
                result_observed_at=NOW + timedelta(seconds=6),
            ),
        ),
    )


@pytest.mark.asyncio
async def test_tool_exchange_route_maps_filters_query_and_response() -> None:
    service = FakeActivityService(_page())

    response = await tool_views.get_routing_tool_exchanges(
        source_scope="openai_responses,anthropic_messages",
        exchange_state=["matched", "unmatched_call", "orphan_result"],
        capability_id=None,
        request_id=None,
        include_total=True,
        limit=20,
        offset=0,
        query=_activity_query(),
        session=object(),
        org=OrganizationRouteAuthContext(
            organization_id="org_123",
            user_id="usr_123",
        ),
        service=service,
    )

    call = service.calls[0]
    assert call["filters"].source_protocols == (
        "openai_responses",
        "anthropic_messages",
    )
    assert call["filters"].router_id == "rtr_123"
    assert call["filters"].api_key_ids == ("oak_123",)
    assert call["filters"].models == ("anthropic/claude-sonnet-4-6",)
    assert call["query"].states == (
        "matched",
        "unmatched_call",
        "orphan_result",
    )
    assert call["query"].limit == 20
    assert call["query"].offset == 0
    assert call["query"].include_total is True
    assert response.total_items == 3
    assert response.next_offset is None
    assert [item.state for item in response.items] == [
        "matched",
        "unmatched_call",
        "orphan_result",
    ]
    assert response.items[0].model_dump() == {
        "state": "matched",
        "tool_call_id": "toolu_read_1",
        "capability_id": "Read",
        "observed_name": "Read",
        "source_protocol": "anthropic_messages",
        "router_id": "rtr_123",
        "api_key_id": "oak_123",
        "call_event_id": "rtse_123",
        "call_request_id": "rreq_call",
        "call_received_at": NOW,
        "call_completed_at": NOW + timedelta(seconds=1),
        "result_observation_id": "rtrso_123",
        "result_request_id": "rreq_result",
        "result_observed_at": NOW + timedelta(seconds=3),
        "result_turnaround_ms": 2000,
    }
    assert response.items[1].model_dump() == {
        "source_protocol": "anthropic_messages",
        "router_id": "rtr_123",
        "api_key_id": "oak_123",
        "state": "unmatched_call",
        "tool_call_id": "toolu_write_2",
        "capability_id": "Write",
        "observed_name": "Write",
        "call_event_id": "rtse_456",
        "call_request_id": "rreq_unmatched",
        "call_received_at": NOW + timedelta(seconds=4),
        "call_completed_at": NOW + timedelta(seconds=5),
    }
    assert response.items[2].model_dump() == {
        "source_protocol": "anthropic_messages",
        "router_id": "rtr_123",
        "api_key_id": "oak_123",
        "state": "orphan_result",
        "tool_call_id": "toolu_unknown_3",
        "result_observation_id": "rtrso_456",
        "result_request_id": "rreq_orphan",
        "result_observed_at": NOW + timedelta(seconds=6),
    }


def test_tool_exchange_route_is_wired_and_validates_bounds() -> None:
    with build_test_client() as client:
        response = client.get(
            "/v1/organizations/current/routing/activity/tool-exchanges",
            headers={"Authorization": "Bearer platform-management-key"},
            params={
                "from": NOW.isoformat(),
                "to": (NOW + timedelta(hours=1)).isoformat(),
                "source_scope": "all",
            },
        )
        invalid_state = client.get(
            "/v1/organizations/current/routing/activity/tool-exchanges",
            headers={"Authorization": "Bearer platform-management-key"},
            params={
                "from": NOW.isoformat(),
                "to": (NOW + timedelta(hours=1)).isoformat(),
                "exchange_state": "executed",
            },
        )
        oversized_page = client.get(
            "/v1/organizations/current/routing/activity/tool-exchanges",
            headers={"Authorization": "Bearer platform-management-key"},
            params={
                "from": NOW.isoformat(),
                "to": (NOW + timedelta(hours=1)).isoformat(),
                "limit": 201,
            },
        )

    assert response.status_code == 200
    assert response.json() == {
        "total_items": 0,
        "items": [],
        "next_offset": None,
    }
    assert invalid_state.status_code == 422
    assert oversized_page.status_code == 422
