from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from agent_host.application import (
    RoutingToolSkillInventoryPage,
    RoutingToolSkillItem,
    RoutingToolSkillTopIdentity,
)

from app.dependencies import OrganizationRouteAuthContext
from app.routes.v1.routing import activity_tools as tool_views
from app.routes.v1.routing.activity_common import ActivityQuery
from tests.helpers import build_test_client

NOW = datetime(2026, 7, 14, tzinfo=UTC)


class FakeActivityService:
    def __init__(self, result: RoutingToolSkillInventoryPage) -> None:
        self.result = result
        self.calls: list[dict[str, Any]] = []

    async def tool_skill_inventory(self, *args: Any, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        return self.result


def _activity_query() -> ActivityQuery:
    return ActivityQuery(
        start=NOW,
        end=NOW + timedelta(days=1),
        router_id="rtr_123",
        api_key_ids=("oak_123",),
        user_ids=("usr_123",),
        models=("openai/gpt-4.1-mini",),
        provider="openai",
        status="completed",
        key_source="subscription",
    )


def _inventory() -> RoutingToolSkillInventoryPage:
    item = RoutingToolSkillItem(
        capability_id="mcp__repo__read_file",
        observed_name="mcp__repo__read_file",
        uses=3,
        identity_count=1,
        top_identity=RoutingToolSkillTopIdentity(
            id="person:usr_123",
            identity_type="person",
            name="Ada",
            detail="ada@example.test",
            uses=3,
        ),
        latest_at=NOW,
    )
    return RoutingToolSkillInventoryPage(
        total_items=21,
        items=(item,),
        next_offset=20,
    )


@pytest.mark.asyncio
async def test_tool_skill_inventory_maps_query_filters_and_response() -> None:
    service = FakeActivityService(result=_inventory())
    response = await tool_views.get_routing_tool_skill_inventory(
        mode="tools",
        source_scope="openai_responses,anthropic_messages",
        search="read",
        sort_by="name",
        sort_direction="asc",
        limit=20,
        offset=40,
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
    assert call["filters"].api_key_ids == ("oak_123",)
    assert call["filters"].user_ids == ("usr_123",)
    assert call["query"].search == "read"
    assert call["query"].sort_by == "name"
    assert call["query"].sort_direction == "asc"
    assert call["query"].limit == 20
    assert call["query"].offset == 40
    assert response.total_items == 21
    assert response.next_offset == 20
    assert response.items[0].capability_id == "mcp__repo__read_file"


def test_tool_skill_inventory_is_wired_in_full_app() -> None:
    with build_test_client() as client:
        response = client.get(
            "/v1/organizations/current/routing/activity/tools-skills/inventory",
            headers={"Authorization": "Bearer platform-management-key"},
            params={
                "mode": "tools",
                "from": NOW.isoformat(),
                "to": (NOW + timedelta(days=1)).isoformat(),
                "search": "read",
                "sort_by": "name",
                "sort_direction": "asc",
                "limit": 20,
                "offset": 0,
            },
        )

    assert response.status_code == 200
    assert response.json() == {
        "total_items": 0,
        "items": [],
        "next_offset": None,
    }
