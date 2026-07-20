from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import HTTPException
import pytest

from agent_host.application import (
    OrganizationPermissionError,
    RoutingActivityApiKeyOption,
    RoutingActivityFilterOptions,
    RoutingActivityModelMix,
    RoutingActivityModelOption,
    RoutingActivityOverview,
    RoutingActivityRouterOption,
    RoutingActivitySeriesPoint,
    RoutingActivitySummary,
    RoutingActivityTopApiKey,
    RoutingActivityUserOption,
)
from app.dependencies import OrganizationRouteAuthContext
from app.routes.v1.routing import activity as activity_views
from tests.helpers import build_test_client

NOW = datetime(2026, 7, 14, tzinfo=UTC)


class FakeActivityService:
    def __init__(self, result: Any = None, exc: Exception | None = None) -> None:
        self.result = result
        self.exc = exc
        self.calls: list[dict[str, Any]] = []

    async def overview(self, *args: Any, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        if self.exc is not None:
            raise self.exc
        return self.result


def _org_context() -> OrganizationRouteAuthContext:
    return OrganizationRouteAuthContext(organization_id="org_123", user_id="usr_123")


def _overview() -> RoutingActivityOverview:
    return RoutingActivityOverview(
        start=NOW,
        end=NOW + timedelta(days=1),
        bucket_seconds=900,
        summary=RoutingActivitySummary(
            messages_sent=2,
            model_steps=3,
            provider_input_tokens=100,
            provider_cache_read_tokens=400,
            provider_cache_write_tokens=50,
            provider_output_tokens=25,
            provider_total_tokens=575,
            provider_spend_usd="0.00125",
            priced_model_steps=2,
            unpriced_model_steps=1,
            predicted_warm_requests=2,
            predicted_warm_without_cache_read=1,
        ),
        series=(
            RoutingActivitySeriesPoint(
                bucket_start=NOW,
                model="openai/gpt-4.1-mini",
                provider="openai",
                messages_sent=2,
                model_steps=3,
                provider_input_tokens=100,
                provider_cache_read_tokens=400,
                provider_cache_write_tokens=50,
                provider_output_tokens=25,
                provider_total_tokens=575,
                provider_spend_usd="0.00125",
                priced_model_steps=2,
                unpriced_model_steps=1,
                predicted_warm_requests=2,
                predicted_warm_without_cache_read=1,
            ),
        ),
        model_mix=(
            RoutingActivityModelMix(
                model="openai/gpt-4.1-mini",
                provider="openai",
                model_steps=3,
            ),
        ),
        top_api_keys=(
            RoutingActivityTopApiKey(
                api_key_id="oak_123",
                label="Engineering",
                key_prefix="dari_example",
                assigned_user_id="usr_123",
                assigned_user_name="Ada",
                messages_sent=2,
                model_steps=3,
                provider_total_tokens=575,
                provider_spend_usd="0.00125",
                priced_model_steps=2,
                unpriced_model_steps=1,
                latest_at=NOW,
            ),
        ),
        filter_options=RoutingActivityFilterOptions(
            routers=(RoutingActivityRouterOption(id="rtr_123", name="Primary"),),
            api_keys=(
                RoutingActivityApiKeyOption(
                    id="oak_123",
                    label="Engineering",
                    key_prefix="dari_example",
                    assigned_user_id="usr_123",
                    assigned_user_name="Ada",
                ),
            ),
            users=(
                RoutingActivityUserOption(
                    id="usr_123",
                    name="Ada",
                    email="ada@example.test",
                ),
            ),
            models=(
                RoutingActivityModelOption(
                    id="openai/gpt-4.1-mini",
                    providers=("openai",),
                ),
            ),
            providers=("openai",),
        ),
    )


@pytest.mark.asyncio
async def test_activity_overview_maps_filters_and_response() -> None:
    service = FakeActivityService(result=_overview())
    response = await activity_views.get_routing_activity_overview(
        from_at=NOW,
        to_at=NOW + timedelta(days=1),
        bucket_seconds=900,
        router_id="rtr_123",
        api_key_id=["oak_123"],
        user_id=["usr_123"],
        model=["openai/gpt-4.1-mini"],
        provider="openai",
        request_status="completed",
        session=object(),
        org=_org_context(),
        service=service,
    )

    filters = service.calls[0]["filters"]
    assert filters.api_key_ids == ("oak_123",)
    assert filters.user_ids == ("usr_123",)
    assert filters.models == ("openai/gpt-4.1-mini",)
    assert response.summary.messages_sent == 2
    assert response.summary.provider_spend_usd == "0.00125"
    assert response.series[0].provider_cache_write_tokens == 50
    assert response.top_api_keys[0].assigned_user_name == "Ada"
    assert response.filter_options.providers == ["openai"]


@pytest.mark.asyncio
async def test_activity_overview_translates_permission_and_filter_errors() -> None:
    common = dict(
        from_at=NOW,
        to_at=NOW + timedelta(days=1),
        bucket_seconds=900,
        router_id=None,
        api_key_id=None,
        user_id=None,
        model=None,
        provider=None,
        request_status=None,
        session=object(),
        org=_org_context(),
    )
    for error, status_code in (
        (OrganizationPermissionError("admin required"), 403),
        (ValueError("bad range"), 400),
    ):
        with pytest.raises(HTTPException) as exc_info:
            await activity_views.get_routing_activity_overview(
                **common,
                service=FakeActivityService(exc=error),
            )
        assert exc_info.value.status_code == status_code


def test_activity_overview_is_wired_in_full_app() -> None:
    with build_test_client() as client:
        response = client.get(
            "/v1/organizations/current/routing/activity/overview",
            headers={"Authorization": "Bearer platform-management-key"},
            params={
                "from": NOW.isoformat(),
                "to": (NOW + timedelta(days=1)).isoformat(),
                "bucket_seconds": 900,
            },
        )

    assert response.status_code == 200
    assert response.json()["summary"]["messages_sent"] == 0
