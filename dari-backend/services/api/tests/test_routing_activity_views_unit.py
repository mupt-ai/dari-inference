from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import HTTPException
import pytest
from sqlalchemy import select

from agent_host.application import (
    OrganizationPermissionError,
    RoutingActivityActivePeoplePoint,
    RoutingActivityApiKeyOption,
    RoutingActivityFilterOptions,
    RoutingActivityIdentity,
    RoutingActivityIdentityApiKey,
    RoutingActivityIdentityModelMix,
    RoutingActivityModelMix,
    RoutingActivityModel,
    RoutingActivityModelOption,
    RoutingActivityModels,
    RoutingActivityModelsSummary,
    RoutingActivityModelTransition,
    RoutingActivityOverview,
    RoutingActivityPeopleKeys,
    RoutingActivityPeopleSeries,
    RoutingActivityPersonSeriesPoint,
    RoutingActivityRouterOption,
    RoutingActivityRouterSeriesPoint,
    RoutingActivityRouters,
    RoutingActivityRouterSummary,
    RoutingActivitySeriesPoint,
    RoutingActivitySeries,
    RoutingActivitySummary,
    RoutingActivityApiKey,
    RoutingActivityKeySource,
    RoutingActivityComparisonUser,
    RoutingActivityUserOption,
    RoutingToolSkillActivity,
    RoutingToolSkillDetail,
    RoutingToolSkillIdentity,
    RoutingToolSkillIdentityApiKey,
    RoutingToolSkillItem,
    RoutingToolSkillOrigin,
    RoutingToolSkillSeriesPoint,
    RoutingToolSkillSource,
    RoutingToolSkillTopIdentity,
    RoutingToolSkillVersion,
)
from agent_host.db import OrganizationMembership, User
from agent_host.domain import OrganizationRole

from app.dependencies import OrganizationRouteAuthContext
from app.routes.v1.routing import activity_core as activity_views
from app.routes.v1.routing import activity_tools as tool_views
from app.routes.v1.routing.activity_common import (
    ActivityQuery,
    activity_source_protocols,
)
from tests.helpers import build_test_client, install_test_supabase_user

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

    async def series(self, *args: Any, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        if self.exc is not None:
            raise self.exc
        return self.result

    async def filter_options(self, *args: Any, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        if self.exc is not None:
            raise self.exc
        return self.result

    async def models(self, *args: Any, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        if self.exc is not None:
            raise self.exc
        return self.result

    async def routers(self, *args: Any, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        if self.exc is not None:
            raise self.exc
        return self.result

    async def people_keys(self, *args: Any, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        if self.exc is not None:
            raise self.exc
        return self.result

    async def people_series(self, *args: Any, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        if self.exc is not None:
            raise self.exc
        return self.result

    async def tool_skills(self, *args: Any, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        if self.exc is not None:
            raise self.exc
        return self.result

    async def tool_skill_detail(self, *args: Any, **kwargs: Any) -> Any:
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
                model="openai/gpt-5.6-sol",
                thinking_level="high",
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
                model="openai/gpt-5.6-sol",
                thinking_level="high",
                provider="openai",
                model_steps=3,
            ),
        ),
        api_keys=(
            RoutingActivityApiKey(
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
        key_sources=(
            RoutingActivityKeySource(
                key_source="subscription",
                model_steps=3,
                provider_input_tokens=100,
                provider_cache_read_tokens=400,
                provider_cache_write_tokens=50,
                provider_output_tokens=25,
                provider_total_tokens=575,
                provider_spend_usd="0.00125",
                priced_model_steps=2,
                unpriced_model_steps=1,
            ),
        ),
    )


def _series() -> RoutingActivitySeries:
    overview = _overview()
    return RoutingActivitySeries(
        start=overview.start,
        end=overview.end,
        bucket_seconds=overview.bucket_seconds,
        summary=overview.summary,
        series=overview.series,
    )


def _routers() -> RoutingActivityRouters:
    return RoutingActivityRouters(
        start=NOW,
        end=NOW + timedelta(days=1),
        bucket_seconds=3600,
        routers=(
            RoutingActivityRouterSummary(
                router_id="rtr_123",
                messages_sent=4,
                completed_requests=3,
                provider_error_requests=1,
                selector_error_requests=0,
                aborted_requests=0,
                provider_spend_usd="0.006",
                savings_vs_most_expensive_usd="0.014",
                series=(
                    RoutingActivityRouterSeriesPoint(
                        bucket_start=NOW,
                        messages_sent=4,
                    ),
                ),
            ),
        ),
    )


def _filter_options() -> RoutingActivityFilterOptions:
    return RoutingActivityFilterOptions(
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
                id="openai/gpt-5.6-sol",
                providers=("openai",),
            ),
        ),
        providers=("openai",),
    )


def _models() -> RoutingActivityModels:
    return RoutingActivityModels(
        start=NOW,
        end=NOW + timedelta(days=1),
        summary=RoutingActivityModelsSummary(
            model_steps=3,
            observed_conversations=2,
            switched_conversations=1,
            model_switches=2,
            thinking_level_switches=2,
            cross_provider_switches=1,
            savings_vs_most_expensive_usd="0.394",
        ),
        models=(
            RoutingActivityModel(
                model="openai/gpt-5.6-sol",
                thinking_level="high",
                provider="openai",
                model_steps=3,
                provider_input_tokens=100,
                provider_cache_read_tokens=400,
                provider_cache_write_tokens=50,
                provider_output_tokens=25,
                provider_total_tokens=575,
                provider_spend_usd="0.00125",
                priced_model_steps=3,
                unpriced_model_steps=0,
                provider_latency_p95_ms=1200,
                non_completed_steps=0,
                savings_vs_most_expensive_usd="0.394",
            ),
        ),
        transitions=(
            RoutingActivityModelTransition(
                from_model="openai/gpt-5.6-sol",
                from_thinking_level="high",
                from_provider="openai",
                to_model="anthropic/claude-fable-5",
                to_thinking_level="medium",
                to_provider="anthropic",
                occurrences=2,
                conversations=1,
                tool_continuations=1,
            ),
            RoutingActivityModelTransition(
                from_model="openai/gpt-5.6-sol",
                from_thinking_level="high",
                from_provider="openai",
                to_model="openai/gpt-5.6-sol",
                to_thinking_level="low",
                to_provider="openai",
                occurrences=2,
                conversations=1,
                tool_continuations=0,
            ),
        ),
    )


def _people_keys() -> RoutingActivityPeopleKeys:
    return RoutingActivityPeopleKeys(
        start=NOW,
        end=NOW + timedelta(days=1),
        identity_count=1,
        limit=20,
        offset=0,
        next_offset=None,
        identities=(
            RoutingActivityIdentity(
                id="person:usr_123",
                identity_type="person",
                user_id="usr_123",
                api_key_id=None,
                name="Ada",
                email="ada@example.test",
                api_keys=(
                    RoutingActivityIdentityApiKey(
                        id="oak_123",
                        label="Engineering",
                        key_prefix="dari_example",
                        status="active",
                        model_steps=3,
                    ),
                ),
                conversations=2,
                messages_sent=2,
                model_steps=3,
                provider_total_tokens=575,
                provider_cache_read_tokens=400,
                provider_spend_usd="0.00125",
                latest_at=NOW,
                model_mix=(
                    RoutingActivityIdentityModelMix(
                        model="openai/gpt-5.6-sol",
                        thinking_level="high",
                        provider="openai",
                        model_steps=3,
                    ),
                ),
            ),
        ),
    )


def _people_series() -> RoutingActivityPeopleSeries:
    return RoutingActivityPeopleSeries(
        start=NOW,
        end=NOW + timedelta(days=1),
        bucket_seconds=900,
        active_people_series=(
            RoutingActivityActivePeoplePoint(
                bucket_start=NOW,
                active_people=1,
            ),
        ),
        comparison_users=(
            RoutingActivityComparisonUser(
                id="usr_123",
                name="Ada",
                email="ada@example.test",
            ),
        ),
        people_series=(
            RoutingActivityPersonSeriesPoint(
                bucket_start=NOW,
                user_id="usr_123",
                messages_sent=2,
                model_steps=3,
                conversations=2,
                provider_total_tokens=575,
                provider_spend_usd="0.00125",
            ),
        ),
    )


def _tool_skill_item() -> RoutingToolSkillItem:
    return RoutingToolSkillItem(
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


def _tool_skill_activity() -> RoutingToolSkillActivity:
    return RoutingToolSkillActivity(
        start=NOW,
        end=NOW + timedelta(days=1),
        bucket_seconds=900,
        mode="tools",
        total_uses=3,
        total_items=1,
        items_truncated=False,
        items=(_tool_skill_item(),),
        series=(
            RoutingToolSkillSeriesPoint(
                bucket_start=NOW,
                capability_id="mcp__repo__read_file",
                observed_name="mcp__repo__read_file",
                uses=3,
            ),
        ),
        aggregate_series=(),
        selected_series_ids=("mcp__repo__read_file",),
    )


def _tool_skill_detail() -> RoutingToolSkillDetail:
    return RoutingToolSkillDetail(
        start=NOW,
        end=NOW + timedelta(days=1),
        bucket_seconds=900,
        mode="skills",
        item=RoutingToolSkillItem(
            capability_id="implementation-journal",
            observed_name="Implementation Journal",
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
        ),
        series=(
            RoutingToolSkillSeriesPoint(
                bucket_start=NOW,
                capability_id="implementation-journal",
                observed_name="Implementation Journal",
                uses=3,
            ),
        ),
        identities=(
            RoutingToolSkillIdentity(
                id="person:usr_123",
                identity_type="person",
                name="Ada",
                detail="ada@example.test",
                uses=3,
                latest_at=NOW,
                api_keys=(
                    RoutingToolSkillIdentityApiKey(
                        id="oak_123",
                        label="Engineering",
                        key_prefix="dari_example",
                        uses=3,
                    ),
                ),
            ),
        ),
        versions=(
            RoutingToolSkillVersion(
                version="sha256:example",
                uses=3,
                latest_at=NOW,
            ),
        ),
        sources=(
            RoutingToolSkillSource(
                source="skill_content_injection",
                uses=3,
            ),
        ),
        origins=(
            RoutingToolSkillOrigin(
                capability_id="codex:name:implementation-journal",
                source_protocol="openai_responses",
                evidence_source="skill_content_injection",
                uses=3,
            ),
        ),
    )


@pytest.mark.asyncio
async def test_activity_filter_options_maps_range_and_response() -> None:
    service = FakeActivityService(result=_filter_options())
    response = await activity_views.get_routing_activity_filter_options(
        source_scope="all",
        query=_activity_query(filtered=False),
        session=object(),
        org=_org_context(),
        service=service,
    )

    assert service.calls[0]["start"] == NOW
    assert service.calls[0]["end"] == NOW + timedelta(days=1)
    assert service.calls[0]["source_protocols"] == (
        "openai_chat",
        "openai_responses",
        "anthropic_messages",
    )
    assert response.routers[0].id == "rtr_123"
    assert response.providers == ["openai"]


def test_activity_source_scope_supports_subsets_and_all_alias() -> None:
    default = ("openai_chat",)
    assert activity_source_protocols(None, default=default) == default
    assert activity_source_protocols("all", default=default) == (
        "openai_chat",
        "openai_responses",
        "anthropic_messages",
    )
    assert activity_source_protocols(
        "anthropic_messages, openai_chat,anthropic_messages",
        default=default,
    ) == ("openai_chat", "anthropic_messages")
    assert activity_source_protocols("none", default=default) == ()

    with pytest.raises(ValueError, match="cannot be combined"):
        activity_source_protocols("all,openai_chat", default=default)
    with pytest.raises(ValueError, match="cannot be combined"):
        activity_source_protocols("none,openai_chat", default=default)
    with pytest.raises(ValueError, match="legacy_unknown"):
        activity_source_protocols("legacy_unknown", default=default)


@pytest.mark.asyncio
async def test_activity_overview_maps_filters_and_response() -> None:
    service = FakeActivityService(result=_overview())
    response = await activity_views.get_routing_activity_overview(
        bucket_seconds=900,
        query=_activity_query(),
        session=object(),
        org=_org_context(),
        service=service,
    )

    filters = service.calls[0]["filters"]
    assert filters.source_protocols == (
        "openai_chat",
        "openai_responses",
        "anthropic_messages",
    )
    assert filters.api_key_ids == ("oak_123",)
    assert filters.user_ids == ("usr_123",)
    assert filters.models == ("openai/gpt-5.6-sol",)
    assert filters.key_source == "subscription"
    assert response.summary.messages_sent == 2
    assert response.summary.provider_spend_usd == "0.00125"
    assert response.series[0].provider_cache_write_tokens == 50
    assert response.api_keys[0].assigned_user_name == "Ada"
    assert response.key_sources[0].key_source == "subscription"
    assert response.key_sources[0].provider_spend_usd == "0.00125"


@pytest.mark.asyncio
async def test_activity_series_maps_filters_without_overview_only_data() -> None:
    service = FakeActivityService(result=_series())
    response = await activity_views.get_routing_activity_series(
        bucket_seconds=900,
        query=_activity_query(),
        session=object(),
        org=_org_context(),
        service=service,
    )

    assert service.calls[0]["filters"].source_protocols == (
        "openai_chat",
        "openai_responses",
        "anthropic_messages",
    )
    assert service.calls[0]["filters"].models == ("openai/gpt-5.6-sol",)
    assert response.summary.messages_sent == 2
    assert response.series[0].provider_cache_write_tokens == 50


@pytest.mark.asyncio
async def test_activity_series_maps_selected_source_protocols() -> None:
    service = FakeActivityService(result=_series())
    await activity_views.get_routing_activity_series(
        bucket_seconds=900,
        source_scope="openai_responses,anthropic_messages",
        query=_activity_query(filtered=False),
        session=object(),
        org=_org_context(),
        service=service,
    )

    assert service.calls[0]["filters"].source_protocols == (
        "openai_responses",
        "anthropic_messages",
    )


@pytest.mark.asyncio
async def test_activity_routers_maps_filters_and_response() -> None:
    service = FakeActivityService(result=_routers())
    response = await activity_views.get_routing_activity_routers(
        bucket_seconds=3600,
        query=_activity_query(filtered=False),
        session=object(),
        org=_org_context(),
        service=service,
    )

    filters = service.calls[0]["filters"]
    assert filters.source_protocols == (
        "openai_chat",
        "openai_responses",
        "anthropic_messages",
    )
    assert filters.bucket_seconds == 3600
    assert response.routers[0].messages_sent == 4
    assert response.routers[0].provider_spend_usd == "0.006"
    assert response.routers[0].savings_vs_most_expensive_usd == "0.014"
    assert response.routers[0].series[0].messages_sent == 4


@pytest.mark.asyncio
async def test_activity_models_maps_filters_and_response() -> None:
    service = FakeActivityService(result=_models())
    response = await activity_views.get_routing_activity_models(
        source_scope="openai_responses,anthropic_messages",
        query=_activity_query(),
        session=object(),
        org=_org_context(),
        service=service,
    )

    filters = service.calls[0]["filters"]
    assert filters.source_protocols == (
        "openai_responses",
        "anthropic_messages",
    )
    assert filters.api_key_ids == ("oak_123",)
    assert filters.user_ids == ("usr_123",)
    assert filters.models == ("openai/gpt-5.6-sol",)
    assert response.summary.model_switches == 2
    assert response.summary.thinking_level_switches == 2
    assert response.summary.switched_conversation_rate == 0.5
    assert response.summary.cross_provider_switch_rate == 0.5
    assert response.models[0].thinking_level == "high"
    assert response.models[0].provider_latency_p95_ms == 1200
    assert response.models[0].provider_cost_per_step_usd == (
        "0.0004166666666666666666666666667"
    )
    assert response.models[0].non_completion_rate == 0
    assert response.transitions[0].tool_continuations == 1
    assert response.transitions[0].to_thinking_level == "medium"
    # Shares divide by model and thinking-level switches together.
    assert [item.switch_share for item in response.transitions] == [0.5, 0.5]
    payload = response.model_dump()
    assert payload["models"][0]["provider_cost_per_step_usd"] == (
        "0.0004166666666666666666666666667"
    )
    assert payload["models"][0]["non_completion_rate"] == 0
    assert payload["models"][0]["savings_vs_most_expensive_usd"] == "0.394"
    assert payload["summary"]["savings_vs_most_expensive_usd"] == "0.394"
    assert payload["transitions"][1]["from_thinking_level"] == "high"
    assert payload["transitions"][1]["to_thinking_level"] == "low"
    assert payload["transitions_truncated"] is False


@pytest.mark.asyncio
async def test_activity_people_keys_maps_range_and_response() -> None:
    service = FakeActivityService(result=_people_keys())
    response = await activity_views.get_routing_activity_people_keys(
        source_scope=None,
        query=_activity_query(),
        search="ada",
        identity_scope="people",
        sort_by="messages",
        sort_direction="asc",
        limit=20,
        offset=0,
        session=object(),
        org=_org_context(),
        service=service,
    )

    filters = service.calls[0]["filters"]
    assert filters.start == NOW
    assert filters.end == NOW + timedelta(days=1)
    assert filters.router_id == "rtr_123"
    assert filters.api_key_ids == ("oak_123",)
    assert filters.user_ids == ("usr_123",)
    assert filters.models == ("openai/gpt-5.6-sol",)
    assert filters.source_protocols == (
        "openai_chat",
        "openai_responses",
        "anthropic_messages",
    )
    query = service.calls[0]["query"]
    assert query.search == "ada"
    assert query.identity_scope == "people"
    assert query.sort_by == "messages"
    assert query.sort_direction == "asc"
    assert response.identity_count == 1
    assert response.identities[0].identity_type == "person"
    assert response.identities[0].api_keys[0].key_prefix == "dari_example"
    assert response.identities[0].model_mix[0].model_steps == 3
    assert response.identities[0].model_mix[0].thinking_level == "high"


@pytest.mark.asyncio
async def test_activity_people_series_maps_selection_and_response() -> None:
    service = FakeActivityService(result=_people_series())
    response = await activity_views.get_routing_activity_people_series(
        bucket_seconds=900,
        comparison_user_id=["usr_123"],
        source_scope="anthropic_messages",
        query=_activity_query(),
        session=object(),
        org=_org_context(),
        service=service,
    )

    assert service.calls[0]["comparison_user_ids"] == ("usr_123",)
    assert service.calls[0]["filters"].source_protocols == ("anthropic_messages",)
    assert response.active_people_series[0].active_people == 1
    assert response.comparison_users[0].name == "Ada"
    assert response.people_series[0].conversations == 2


@pytest.mark.asyncio
async def test_tool_skill_activity_maps_filters_series_and_response() -> None:
    service = FakeActivityService(result=_tool_skill_activity())
    response = await tool_views.get_routing_tool_skill_activity(
        mode="tools",
        bucket_seconds=900,
        series_metric="uses",
        query=_activity_query(),
        series_id=["mcp__repo__read_file"],
        session=object(),
        org=_org_context(),
        service=service,
    )

    filters = service.calls[0]["filters"]
    assert filters.source_protocols == (
        "openai_chat",
        "openai_responses",
        "anthropic_messages",
    )
    assert filters.api_key_ids == ("oak_123",)
    assert filters.user_ids == ("usr_123",)
    assert service.calls[0]["mode"] == "tools"
    assert service.calls[0]["series_metric"] == "uses"
    assert service.calls[0]["series_ids"] == ("mcp__repo__read_file",)
    assert response.total_uses == 3
    assert response.items[0].top_identity is not None
    assert response.items[0].top_identity.name == "Ada"
    assert response.series[0].capability_id == "mcp__repo__read_file"


@pytest.mark.asyncio
async def test_skill_activity_forwards_combined_series_ranking() -> None:
    service = FakeActivityService(result=_tool_skill_activity())
    await tool_views.get_routing_tool_skill_activity(
        mode="skills",
        bucket_seconds=900,
        series_metric="activity",
        query=_activity_query(),
        series_id=None,
        session=object(),
        org=_org_context(),
        service=service,
    )

    assert service.calls[0]["mode"] == "skills"
    assert service.calls[0]["series_metric"] == "activity"


@pytest.mark.asyncio
async def test_tool_skill_detail_maps_identity_versions_and_sources() -> None:
    service = FakeActivityService(result=_tool_skill_detail())
    response = await tool_views.get_routing_tool_skill_detail(
        mode="skills",
        capability_id="implementation-journal",
        bucket_seconds=900,
        source_scope="openai_responses,anthropic_messages",
        query=_activity_query(filtered=False),
        session=object(),
        org=_org_context(),
        service=service,
    )

    assert service.calls[0]["capability_id"] == "implementation-journal"
    assert service.calls[0]["filters"].source_protocols == (
        "openai_responses",
        "anthropic_messages",
    )
    assert response.item.observed_name == "Implementation Journal"
    assert response.identities[0].api_keys[0].id == "oak_123"
    assert response.versions[0].version == "sha256:example"
    assert response.sources[0].source == "skill_content_injection"
    assert response.origins[0].capability_id == ("codex:name:implementation-journal")
    assert response.origins[0].source_protocol == "openai_responses"


@pytest.mark.asyncio
async def test_activity_overview_maps_selected_source_protocols() -> None:
    service = FakeActivityService(result=_overview())
    await activity_views.get_routing_activity_overview(
        bucket_seconds=900,
        source_scope="openai_responses,anthropic_messages",
        query=_activity_query(filtered=False),
        session=object(),
        org=_org_context(),
        service=service,
    )

    assert service.calls[0]["filters"].source_protocols == (
        "openai_responses",
        "anthropic_messages",
    )


@pytest.mark.asyncio
async def test_activity_overview_translates_permission_and_filter_errors() -> None:
    common = dict(
        bucket_seconds=900,
        query=_activity_query(filtered=False),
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


def test_activity_overview_rejects_unknown_or_ambiguous_source_scope() -> None:
    with build_test_client() as client:
        responses = [
            client.get(
                "/v1/organizations/current/routing/activity/overview",
                headers={"Authorization": "Bearer platform-management-key"},
                params={
                    "from": NOW.isoformat(),
                    "to": (NOW + timedelta(days=1)).isoformat(),
                    "bucket_seconds": 900,
                    "source_scope": source_scope,
                },
            )
            for source_scope in ("legacy_unknown", "all,openai_chat", "")
        ]

    assert [response.status_code for response in responses] == [400, 400, 400]


def test_activity_models_is_wired_in_full_app() -> None:
    with build_test_client() as client:
        response = client.get(
            "/v1/organizations/current/routing/activity/models",
            headers={"Authorization": "Bearer platform-management-key"},
            params={
                "from": NOW.isoformat(),
                "to": (NOW + timedelta(days=1)).isoformat(),
            },
        )

    assert response.status_code == 200
    assert response.json()["summary"]["model_switches"] == 0
    assert response.json()["summary"]["switched_conversation_rate"] == 0
    assert response.json()["summary"]["cross_provider_switch_rate"] == 0
    assert response.json()["transitions_truncated"] is False


def test_activity_models_requires_authentication() -> None:
    with build_test_client() as client:
        response = client.get(
            "/v1/organizations/current/routing/activity/models",
            params={
                "from": NOW.isoformat(),
                "to": (NOW + timedelta(days=1)).isoformat(),
            },
        )

    assert response.status_code == 401
    assert response.json()["detail"] == "Missing or invalid API key"


def test_activity_models_explicit_org_limits_cross_org_reads_to_platform_admins() -> (
    None
):
    """Owner/admin members and platform admins read; members and outsiders cannot."""
    with build_test_client() as client:
        owner = install_test_supabase_user(
            client.app,
            token="header.owner.matrix",
            subject="sup_owner_matrix",
            email="owner-matrix@example.test",
            display_name="Owner",
        )
        member = install_test_supabase_user(
            client.app,
            token="header.member.matrix",
            subject="sup_member_matrix",
            email="member-matrix@example.test",
            display_name="Member",
        )
        outsider = install_test_supabase_user(
            client.app,
            token="header.outsider.matrix",
            subject="sup_outsider_matrix",
            email="outsider-matrix@example.test",
            display_name="Outsider",
        )
        platform_admin = install_test_supabase_user(
            client.app,
            token="header.padmin.matrix",
            subject="sup_padmin_matrix",
            email="avyay@mupt.ai",
            display_name="Platform Admin",
        )

        def bearer(token: str) -> dict[str, str]:
            return {"Authorization": f"Bearer {token}"}

        organization_id = client.post("/v1/me/bootstrap", headers=bearer(owner)).json()[
            "organizations"
        ][0]["id"]
        for token in (member, outsider, platform_admin):
            assert (
                client.post("/v1/me/bootstrap", headers=bearer(token)).status_code
                == 200
            )

        async def add_member_role() -> None:
            session_factory = client.app.state.db_session_factory
            async with session_factory() as session:
                user_id = (
                    await session.execute(
                        select(User.id).where(
                            User.email == "member-matrix@example.test"
                        )
                    )
                ).scalar_one()
                session.add(
                    OrganizationMembership(
                        organization_id=organization_id,
                        user_id=user_id,
                        role=OrganizationRole.MEMBER,
                    )
                )
                await session.commit()

        asyncio.run(add_member_role())

        path = f"/v1/organizations/{organization_id}/routing/activity/models"
        params = {
            "from": NOW.isoformat(),
            "to": (NOW + timedelta(days=1)).isoformat(),
        }
        statuses = {
            "owner": client.get(path, params=params, headers=bearer(owner)).status_code,
            "same_org_member": client.get(
                path, params=params, headers=bearer(member)
            ).status_code,
            "outsider": client.get(
                path, params=params, headers=bearer(outsider)
            ).status_code,
            "platform_admin_non_member": client.get(
                path, params=params, headers=bearer(platform_admin)
            ).status_code,
            "no_credentials": client.get(path, params=params).status_code,
        }

    assert statuses == {
        "owner": 200,
        "same_org_member": 403,
        "outsider": 403,
        "platform_admin_non_member": 200,
        "no_credentials": 401,
    }


def test_activity_people_keys_is_wired_in_full_app() -> None:
    with build_test_client() as client:
        response = client.get(
            "/v1/organizations/current/routing/activity/people-keys",
            headers={"Authorization": "Bearer platform-management-key"},
            params={
                "from": NOW.isoformat(),
                "to": (NOW + timedelta(days=1)).isoformat(),
            },
        )

    assert response.status_code == 200
    assert response.json()["identities"] == []


def test_activity_people_series_is_wired_in_full_app() -> None:
    with build_test_client() as client:
        response = client.get(
            "/v1/organizations/current/routing/activity/people-series",
            headers={"Authorization": "Bearer platform-management-key"},
            params={
                "from": NOW.isoformat(),
                "to": (NOW + timedelta(days=1)).isoformat(),
                "bucket_seconds": 900,
            },
        )

    assert response.status_code == 200
    assert response.json()["people_series"] == []


def test_activity_routers_is_wired_in_full_app() -> None:
    with build_test_client() as client:
        response = client.get(
            "/v1/organizations/current/routing/activity/routers",
            headers={"Authorization": "Bearer platform-management-key"},
            params={
                "from": NOW.isoformat(),
                "to": (NOW + timedelta(days=1)).isoformat(),
                "bucket_seconds": 3600,
            },
        )

    assert response.status_code == 200
    assert response.json()["routers"] == []


def test_tool_skill_activity_is_wired_in_full_app() -> None:
    with build_test_client() as client:
        response = client.get(
            "/v1/organizations/current/routing/activity/tools-skills",
            headers={"Authorization": "Bearer platform-management-key"},
            params={
                "mode": "tools",
                "from": NOW.isoformat(),
                "to": (NOW + timedelta(days=1)).isoformat(),
                "bucket_seconds": 900,
            },
        )

    assert response.status_code == 200
    assert response.json()["total_uses"] == 0
    assert response.json()["items"] == []
