from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from agent_host.application import (
    SUPPORTED_ACTIVITY_SOURCE_PROTOCOLS,
    RoutingActivityFilters,
    RoutingActivityModelsFilters,
    RoutingActivityPeopleKeysQuery,
    validated_activity_source_protocols,
)
from agent_host.contracts import CreateOrganizationApiKeyRequest
from agent_host.db import OrganizationApiKey, OrganizationMembership, User
from agent_host.domain import OrganizationRole

from routing_activity_test_support import (
    ActivityEnv,
    activity_env as activity_env,
    make_request,
    seed_activity,
)

CHAT_ACTIVITY_SOURCE_PROTOCOLS = ("openai_chat",)


@pytest.mark.asyncio
async def test_overview_aggregates_provider_activity_without_selector_cost(
    activity_env: ActivityEnv,
) -> None:
    start, end = await seed_activity(activity_env)
    activity_env.session.add_all(
        [
            make_request(
                activity_env,
                suffix="unknown-source-excluded",
                received_at=start + timedelta(minutes=10),
                source_protocol="legacy_unknown",
                total_tokens=999_999,
                cost="99",
            ),
            make_request(
                activity_env,
                suffix="null-source-excluded",
                received_at=start + timedelta(minutes=15),
                source_protocol=None,
                total_tokens=999_999,
                cost="99",
            ),
        ]
    )
    await activity_env.session.commit()

    overview = await activity_env.service.overview(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        filters=RoutingActivityFilters(
            start=start,
            end=end,
            bucket_seconds=1800,
            source_protocols=SUPPORTED_ACTIVITY_SOURCE_PROTOCOLS,
        ),
    )

    assert overview.summary.messages_sent == 5
    assert overview.summary.model_steps == 6
    assert overview.summary.provider_input_tokens == 760
    assert overview.summary.provider_cache_read_tokens == 1940
    assert overview.summary.provider_cache_write_tokens == 200
    assert overview.summary.provider_output_tokens == 200
    assert overview.summary.provider_total_tokens == 3100
    assert Decimal(overview.summary.provider_spend_usd or "0") == Decimal("0.0023")
    assert overview.summary.priced_model_steps == 4
    assert overview.summary.unpriced_model_steps == 1
    assert overview.summary.predicted_warm_requests == 3
    assert overview.summary.predicted_warm_without_cache_read == 1

    assert sorted({point.bucket_start for point in overview.series}) == [
        start,
        start + timedelta(minutes=30),
        start + timedelta(hours=1),
        start + timedelta(hours=2),
    ]
    assert [(item.model, item.model_steps) for item in overview.model_mix] == [
        ("openai/gpt-5.6-sol", 2),
        ("anthropic/claude-fable-5", 1),
        ("anthropic/claude-haiku-4-5", 1),
        ("openai/gpt-5.5", 1),
        ("selector-unresolved", 1),
    ]

    series = await activity_env.service.series(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        filters=RoutingActivityFilters(
            start=start,
            end=end,
            bucket_seconds=1800,
            source_protocols=CHAT_ACTIVITY_SOURCE_PROTOCOLS,
        ),
    )
    assert series.summary.messages_sent == 3
    assert series.summary.model_steps == 4
    assert series.summary.provider_total_tokens == 2870
    assert Decimal(series.summary.provider_spend_usd or "0") == Decimal("0.0018")
    assert {point.model for point in series.series} == {
        "openai/gpt-5.6-sol",
        "anthropic/claude-fable-5",
        "selector-unresolved",
    }

    keys = {key.api_key_id: key for key in overview.api_keys}
    assert keys[activity_env.assigned_key_id].label == "Owner Codex"
    assert keys[activity_env.assigned_key_id].assigned_user_name == "Activity Owner"
    assert keys[activity_env.assigned_key_id].messages_sent == 2
    assert keys[activity_env.assigned_key_id].model_steps == 3
    assert keys[activity_env.shared_key_id].assigned_user_id is None
    assert keys[activity_env.shared_key_id].messages_sent == 2
    assert keys[None].label == "Unattributed"

    options = await activity_env.service.filter_options(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        start=start,
        end=end,
        source_protocols=CHAT_ACTIVITY_SOURCE_PROTOCOLS,
    )
    assert [(item.id, item.name) for item in options.routers] == [
        (activity_env.router_id, "Activity Router")
    ]
    assert {item.id for item in options.api_keys} == {
        activity_env.assigned_key_id,
        activity_env.shared_key_id,
    }
    assert [(item.id, item.name) for item in options.users] == [
        (activity_env.user_id, "Activity Owner")
    ]
    assert options.providers == ("anthropic", "openai")

    all_protocol_options = await activity_env.service.filter_options(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        start=start,
        end=end,
        source_protocols=SUPPORTED_ACTIVITY_SOURCE_PROTOCOLS,
    )
    assert {item.id for item in all_protocol_options.models} >= {
        "openai/gpt-5.5",
        "anthropic/claude-haiku-4-5",
    }

    responses_only = await activity_env.service.overview(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        filters=RoutingActivityFilters(
            start=start,
            end=end,
            bucket_seconds=1800,
            source_protocols=("openai_responses",),
        ),
    )
    assert responses_only.summary.messages_sent == 1
    assert responses_only.summary.model_steps == 1
    assert responses_only.summary.provider_total_tokens == 110


@pytest.mark.asyncio
async def test_router_activity_aggregates_health_costs_and_hourly_volume(
    activity_env: ActivityEnv,
) -> None:
    start = datetime(2026, 7, 14, tzinfo=UTC)
    second_router = await activity_env.router_service.create_router(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        name="Second Activity Router",
        enabled_models=["openai/gpt-5.6-sol"],
        provider_keys={"openai": "sk-openai"},
    )
    third_router = await activity_env.router_service.create_router(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        name="Unestimated Activity Router",
        enabled_models=["openai/gpt-5.6-sol"],
        provider_keys={"openai": "sk-openai"},
    )
    activity_env.session.add_all(
        [
            make_request(
                activity_env,
                suffix="router-health-completed-1",
                received_at=start + timedelta(minutes=10),
                cost="0.001",
                benchmark_replay_cost_usd="0.004",
            ),
            make_request(
                activity_env,
                suffix="router-health-completed-2",
                received_at=start + timedelta(minutes=20),
                cost="0.002",
                benchmark_replay_cost_usd="0.005",
            ),
            make_request(
                activity_env,
                suffix="router-health-tool-continuation",
                received_at=start + timedelta(minutes=30),
                request_kind="tool_continuation",
                cost="0.001",
                benchmark_replay_cost_usd="0.002",
            ),
            make_request(
                activity_env,
                suffix="router-health-provider-error",
                received_at=start + timedelta(hours=1, minutes=10),
                status="provider_error",
                cost="0.003",
                benchmark_replay_cost_usd="0.006",
            ),
            make_request(
                activity_env,
                suffix="router-health-selector-error",
                received_at=start + timedelta(hours=1, minutes=20),
                status="selector_error",
                model=None,
                provider=None,
                cost=None,
                pricing_known=False,
            ),
            make_request(
                activity_env,
                suffix="router-health-aborted",
                received_at=start + timedelta(hours=1, minutes=30),
                status="aborted",
                model=None,
                provider=None,
                cost=None,
                pricing_known=False,
            ),
            make_request(
                activity_env,
                suffix="router-health-second",
                received_at=start + timedelta(hours=2),
                router_id=second_router.id,
                cost="0.004",
                benchmark_replay_cost_usd="0.002",
            ),
            make_request(
                activity_env,
                suffix="router-health-third",
                received_at=start + timedelta(hours=3),
                router_id=third_router.id,
                cost="0.005",
            ),
        ]
    )
    await activity_env.session.commit()

    activity = await activity_env.service.routers(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        filters=RoutingActivityFilters(
            start=start,
            end=start + timedelta(hours=4),
            bucket_seconds=3600,
            source_protocols=SUPPORTED_ACTIVITY_SOURCE_PROTOCOLS,
        ),
    )

    routers = {item.router_id: item for item in activity.routers}
    primary = routers[activity_env.router_id]
    assert primary.messages_sent == 5
    assert primary.completed_requests == 3
    assert primary.provider_error_requests == 1
    assert primary.selector_error_requests == 1
    assert primary.aborted_requests == 1
    assert Decimal(primary.provider_spend_usd or "0") == Decimal("0.007")
    # The only enabled model is also the benchmark, so replay artifacts cannot
    # create positive savings against itself.
    assert Decimal(primary.savings_vs_most_expensive_usd or "0") == Decimal("0")
    assert [(point.bucket_start, point.messages_sent) for point in primary.series] == [
        (start, 2),
        (start + timedelta(hours=1), 3),
    ]
    primary_overview = await activity_env.service.overview(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        filters=RoutingActivityFilters(
            start=start,
            end=start + timedelta(hours=4),
            bucket_seconds=3600,
            source_protocols=SUPPORTED_ACTIVITY_SOURCE_PROTOCOLS,
            router_id=activity_env.router_id,
        ),
    )
    assert primary.messages_sent == primary_overview.summary.messages_sent

    secondary = routers[second_router.id]
    assert secondary.messages_sent == 1
    assert secondary.completed_requests == 1
    assert Decimal(secondary.provider_spend_usd or "0") == Decimal("0.004")
    # A lone benchmark-model step is its own counterfactual: the replay's
    # $0.002 shortfall is estimator drift, not a switch-back rebuild.
    assert Decimal(secondary.savings_vs_most_expensive_usd or "0") == Decimal("0")
    assert [
        (point.bucket_start, point.messages_sent) for point in secondary.series
    ] == [(start + timedelta(hours=2), 1)]

    unestimated = routers[third_router.id]
    assert Decimal(unestimated.provider_spend_usd or "0") == Decimal("0.005")
    assert unestimated.savings_vs_most_expensive_usd is None


def test_activity_source_protocols_are_validated_and_canonicalized() -> None:
    assert validated_activity_source_protocols(
        ("anthropic_messages", "openai_chat", "anthropic_messages")
    ) == ("openai_chat", "anthropic_messages")

    assert validated_activity_source_protocols(()) == ()
    with pytest.raises(ValueError, match="legacy_unknown"):
        validated_activity_source_protocols(("legacy_unknown",))


@pytest.mark.asyncio
async def test_overview_returns_all_matching_api_keys(
    activity_env: ActivityEnv,
) -> None:
    start = datetime(2026, 7, 14, tzinfo=UTC)
    created_keys = [
        await activity_env.organization_service.create_api_key(
            activity_env.session,
            activity_env.organization_id,
            CreateOrganizationApiKeyRequest(
                label=f"Activity Key {index:02d}",
                key_type="routing",
            ),
            user_id=activity_env.user_id,
        )
        for index in range(21)
    ]
    activity_env.session.add_all(
        [
            make_request(
                activity_env,
                suffix=f"api-key-{index:02d}",
                received_at=start + timedelta(minutes=index),
                api_key_id=created.metadata.id,
                attributed_user_id=activity_env.user_id,
                total_tokens=index + 1,
            )
            for index, created in enumerate(created_keys)
        ]
    )
    await activity_env.session.commit()

    overview = await activity_env.service.overview(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        filters=RoutingActivityFilters(
            start=start,
            end=start + timedelta(hours=1),
            bucket_seconds=1800,
            source_protocols=CHAT_ACTIVITY_SOURCE_PROTOCOLS,
        ),
    )

    assert len(overview.api_keys) == 21
    assert {item.api_key_id for item in overview.api_keys} == {
        created.metadata.id for created in created_keys
    }


@pytest.mark.asyncio
async def test_people_keys_aggregates_request_time_identities_and_series(
    activity_env: ActivityEnv,
) -> None:
    start, end = await seed_activity(activity_env)

    activity = await activity_env.service.people_keys(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        filters=RoutingActivityModelsFilters(
            start=start,
            end=end,
            source_protocols=CHAT_ACTIVITY_SOURCE_PROTOCOLS,
        ),
    )

    identities = {identity.id: identity for identity in activity.identities}
    person = identities[f"person:{activity_env.user_id}"]
    assert person.identity_type == "person"
    assert person.name == "Activity Owner"
    assert person.email == "activity-owner@example.test"
    assert [key.id for key in person.api_keys] == [activity_env.assigned_key_id]
    assert person.api_keys[0].model_steps == 2
    assert person.conversations == 1
    assert person.messages_sent == 1
    assert person.model_steps == 2
    assert person.provider_total_tokens == 2070
    assert person.provider_cache_read_tokens == 1875
    assert Decimal(person.provider_spend_usd or "0") == Decimal("0.0018")
    assert [(item.model, item.model_steps) for item in person.model_mix] == [
        ("openai/gpt-5.6-sol", 2)
    ]

    shared = identities[f"key:{activity_env.shared_key_id}"]
    assert shared.identity_type == "api_key"
    assert shared.name == "Support Shared"
    assert shared.user_id is None
    assert shared.messages_sent == 1
    assert shared.provider_spend_usd is None
    assert [key.id for key in shared.api_keys] == [activity_env.shared_key_id]

    unattributed = identities["unattributed"]
    assert unattributed.api_key_id is None
    assert unattributed.name == "Unattributed"
    assert unattributed.model_steps == 1

    charts = await activity_env.service.people_series(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        filters=RoutingActivityFilters(
            start=start,
            end=end,
            bucket_seconds=1800,
            source_protocols=CHAT_ACTIVITY_SOURCE_PROTOCOLS,
        ),
    )
    assert len(charts.people_series) == 1
    point = charts.people_series[0]
    assert point.bucket_start == start
    assert point.user_id == activity_env.user_id
    assert point.messages_sent == 1
    assert point.model_steps == 2
    assert point.conversations == 1
    assert point.provider_total_tokens == 2070
    assert Decimal(point.provider_spend_usd or "0") == Decimal("0.0018")


@pytest.mark.asyncio
async def test_people_keys_groups_multiple_keys_under_the_assigned_person(
    activity_env: ActivityEnv,
) -> None:
    start, end = await seed_activity(activity_env)
    secondary_key = await activity_env.organization_service.create_api_key(
        activity_env.session,
        activity_env.organization_id,
        CreateOrganizationApiKeyRequest(
            label="Secondary Workflow",
            key_type="routing",
        ),
        user_id=activity_env.user_id,
    )
    activity_env.session.add(
        make_request(
            activity_env,
            suffix="secondary-key",
            received_at=start + timedelta(minutes=5),
            api_key_id=secondary_key.metadata.id,
            attributed_user_id=activity_env.user_id,
            conversation_id="conversation-secondary",
            total_tokens=400,
            cost="0.0004",
        )
    )
    await activity_env.session.commit()

    activity = await activity_env.service.people_keys(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        filters=RoutingActivityModelsFilters(
            start=start,
            end=end,
            source_protocols=CHAT_ACTIVITY_SOURCE_PROTOCOLS,
        ),
    )

    person = next(
        identity
        for identity in activity.identities
        if identity.user_id == activity_env.user_id
    )
    keys = {key.id: key for key in person.api_keys}
    assert set(keys) == {activity_env.assigned_key_id, secondary_key.metadata.id}
    assert keys[activity_env.assigned_key_id].model_steps == 2
    assert keys[secondary_key.metadata.id].model_steps == 1
    assert person.conversations == 2
    assert person.messages_sent == 2
    assert person.model_steps == 3


@pytest.mark.asyncio
async def test_people_keys_conversation_count_uses_request_row_fallback(
    activity_env: ActivityEnv,
) -> None:
    start = datetime(2026, 7, 14, tzinfo=UTC)
    activity_env.session.add_all(
        [
            make_request(
                activity_env,
                suffix="explicit-conversation",
                received_at=start,
                api_key_id=activity_env.assigned_key_id,
                attributed_user_id=activity_env.user_id,
                conversation_id="request-marker-collision",
            ),
            make_request(
                activity_env,
                suffix="marker-collision",
                received_at=start + timedelta(seconds=1),
                api_key_id=activity_env.assigned_key_id,
                attributed_user_id=activity_env.user_id,
                has_conversation=False,
            ),
        ]
    )
    await activity_env.session.commit()

    activity = await activity_env.service.people_keys(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        filters=RoutingActivityModelsFilters(
            start=start - timedelta(minutes=1),
            end=start + timedelta(minutes=1),
            source_protocols=CHAT_ACTIVITY_SOURCE_PROTOCOLS,
        ),
    )

    person = next(
        identity
        for identity in activity.identities
        if identity.user_id == activity_env.user_id
    )
    assert person.conversations == 2

    charts = await activity_env.service.people_series(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        filters=RoutingActivityFilters(
            start=start,
            end=start + timedelta(minutes=1),
            bucket_seconds=60,
            source_protocols=CHAT_ACTIVITY_SOURCE_PROTOCOLS,
        ),
        comparison_user_ids=(activity_env.user_id,),
    )
    assert len(charts.people_series) == 1
    assert charts.people_series[0].conversations == 2


@pytest.mark.asyncio
async def test_people_counts_compacted_context_runs_as_one_agent_session(
    activity_env: ActivityEnv,
) -> None:
    start = datetime(2026, 7, 14, tzinfo=UTC)
    activity_env.session.add_all(
        [
            make_request(
                activity_env,
                suffix="before-compaction",
                received_at=start,
                api_key_id=activity_env.assigned_key_id,
                attributed_user_id=activity_env.user_id,
                conversation_id="context-run-before",
                agent_session_id="agent-session-stable",
            ),
            make_request(
                activity_env,
                suffix="after-compaction",
                received_at=start + timedelta(seconds=1),
                api_key_id=activity_env.assigned_key_id,
                attributed_user_id=activity_env.user_id,
                conversation_id="context-run-after",
                agent_session_id="agent-session-stable",
            ),
        ]
    )
    await activity_env.session.commit()

    activity = await activity_env.service.people_keys(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        filters=RoutingActivityModelsFilters(
            start=start - timedelta(minutes=1),
            end=start + timedelta(minutes=1),
            source_protocols=CHAT_ACTIVITY_SOURCE_PROTOCOLS,
        ),
    )
    person = next(
        identity
        for identity in activity.identities
        if identity.user_id == activity_env.user_id
    )
    assert person.conversations == 1

    charts = await activity_env.service.people_series(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        filters=RoutingActivityFilters(
            start=start,
            end=start + timedelta(minutes=1),
            bucket_seconds=60,
            source_protocols=CHAT_ACTIVITY_SOURCE_PROTOCOLS,
        ),
        comparison_user_ids=(activity_env.user_id,),
    )
    assert len(charts.people_series) == 1
    assert charts.people_series[0].conversations == 1


@pytest.mark.asyncio
async def test_people_keys_pages_searches_and_sorts_more_than_twenty_identities(
    activity_env: ActivityEnv,
) -> None:
    start = datetime(2026, 7, 14, tzinfo=UTC)
    created_keys = []
    for index in range(23):
        created = await activity_env.organization_service.create_api_key(
            activity_env.session,
            activity_env.organization_id,
            CreateOrganizationApiKeyRequest(
                label=f"Bounded Key {index:02d}",
                key_type="routing",
            ),
            user_id=activity_env.user_id,
        )
        key = await activity_env.session.get(OrganizationApiKey, created.metadata.id)
        assert key is not None
        key.attributed_to_user_id = None
        created_keys.append(created)
    activity_env.session.add_all(
        [
            make_request(
                activity_env,
                suffix=f"bounded-key-{index:02d}",
                received_at=start + timedelta(minutes=index),
                api_key_id=created.metadata.id,
                total_tokens=index + 1,
            )
            for index, created in enumerate(created_keys)
        ]
    )
    await activity_env.session.commit()
    filters = RoutingActivityModelsFilters(
        start=start,
        end=start + timedelta(hours=1),
        source_protocols=CHAT_ACTIVITY_SOURCE_PROTOCOLS,
    )

    first_page = await activity_env.service.people_keys(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        filters=filters,
        query=RoutingActivityPeopleKeysQuery(
            identity_scope="keys",
            sort_by="tokens",
            sort_direction="desc",
            limit=20,
        ),
    )
    assert first_page.identity_count == 23
    assert len(first_page.identities) == 20
    assert first_page.next_offset == 20
    assert first_page.identities[0].name == "Bounded Key 22"

    second_page = await activity_env.service.people_keys(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        filters=filters,
        query=RoutingActivityPeopleKeysQuery(
            identity_scope="keys",
            sort_by="tokens",
            sort_direction="desc",
            limit=20,
            offset=20,
        ),
    )
    assert [identity.name for identity in second_page.identities] == [
        "Bounded Key 02",
        "Bounded Key 01",
        "Bounded Key 00",
    ]
    assert second_page.next_offset is None

    search_result = await activity_env.service.people_keys(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        filters=filters,
        query=RoutingActivityPeopleKeysQuery(
            search="bounded key 17",
            identity_scope="keys",
        ),
    )
    assert search_result.identity_count == 1
    assert [identity.name for identity in search_result.identities] == [
        "Bounded Key 17"
    ]


@pytest.mark.asyncio
async def test_people_keys_bounds_comparison_series_and_counts_active_people(
    activity_env: ActivityEnv,
) -> None:
    start = datetime(2026, 7, 14, tzinfo=UTC)
    user_ids = tuple(f"usr_compare_{index:02d}" for index in range(12))
    activity_env.session.add_all(
        [
            User(
                id=user_id,
                supabase_user_id=f"sup_{user_id}",
                email=f"compare-{index:02d}@example.test",
                display_name=f"Compare Person {index:02d}",
            )
            for index, user_id in enumerate(user_ids)
        ]
    )
    activity_env.session.add_all(
        [
            OrganizationMembership(
                organization_id=activity_env.organization_id,
                user_id=user_id,
                role=OrganizationRole.MEMBER,
            )
            for user_id in user_ids
        ]
    )
    await activity_env.session.flush()

    requests = []
    for index, user_id in enumerate(user_ids):
        created = await activity_env.organization_service.create_api_key(
            activity_env.session,
            activity_env.organization_id,
            CreateOrganizationApiKeyRequest(
                label=f"Comparison Key {index:02d}",
                key_type="routing",
            ),
            user_id=activity_env.user_id,
        )
        key = await activity_env.session.get(OrganizationApiKey, created.metadata.id)
        assert key is not None
        key.attributed_to_user_id = user_id
        requests.append(
            make_request(
                activity_env,
                suffix=f"comparison-{index:02d}",
                received_at=start + timedelta(minutes=index),
                api_key_id=created.metadata.id,
                attributed_user_id=user_id,
                total_tokens=100 + index,
            )
        )
    activity_env.session.add_all(requests)
    await activity_env.session.commit()
    filters = RoutingActivityFilters(
        start=start,
        end=start + timedelta(hours=1),
        bucket_seconds=1800,
        source_protocols=CHAT_ACTIVITY_SOURCE_PROTOCOLS,
    )

    activity = await activity_env.service.people_series(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        filters=filters,
        comparison_user_ids=user_ids[:10],
    )
    assert [user.id for user in activity.comparison_users] == list(user_ids[:10])
    assert {point.user_id for point in activity.people_series} == set(user_ids[:10])
    assert [point.active_people for point in activity.active_people_series] == [12]

    default_activity = await activity_env.service.people_series(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        filters=filters,
    )
    assert len(default_activity.comparison_users) == 3
    assert len({point.user_id for point in default_activity.people_series}) == 3

    with pytest.raises(ValueError, match="at most 10"):
        await activity_env.service.people_series(
            activity_env.session,
            activity_env.organization_id,
            user_id=activity_env.user_id,
            filters=filters,
            comparison_user_ids=user_ids,
        )


@pytest.mark.asyncio
async def test_people_keys_applies_shared_activity_dimensions(
    activity_env: ActivityEnv,
) -> None:
    start, end = await seed_activity(activity_env)

    activity = await activity_env.service.people_keys(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        filters=RoutingActivityModelsFilters(
            start=start,
            end=end,
            source_protocols=CHAT_ACTIVITY_SOURCE_PROTOCOLS,
            router_id=activity_env.router_id,
            api_key_ids=(activity_env.shared_key_id,),
            models=("anthropic/claude-fable-5",),
            provider="anthropic",
            status="completed",
        ),
    )

    assert [item.id for item in activity.identities] == [
        f"key:{activity_env.shared_key_id}"
    ]
    identity = activity.identities[0]
    assert identity.messages_sent == 1
    assert identity.model_steps == 1
    assert identity.provider_total_tokens == 800
    assert [(item.model, item.model_steps) for item in identity.model_mix] == [
        ("anthropic/claude-fable-5", 1)
    ]


@pytest.mark.asyncio
async def test_overview_applies_model_identity_provider_and_status_filters(
    activity_env: ActivityEnv,
) -> None:
    start, end = await seed_activity(activity_env)

    assigned = await activity_env.service.overview(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        filters=RoutingActivityFilters(
            start=start,
            end=end,
            bucket_seconds=1800,
            source_protocols=CHAT_ACTIVITY_SOURCE_PROTOCOLS,
            user_ids=(activity_env.user_id,),
            models=("openai/gpt-5.6-sol",),
            provider="openai",
            status="completed",
        ),
    )
    assert assigned.summary.messages_sent == 1
    assert assigned.summary.model_steps == 2
    assert assigned.summary.provider_total_tokens == 2070

    unresolved = await activity_env.service.overview(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        filters=RoutingActivityFilters(
            start=start,
            end=end,
            bucket_seconds=1800,
            source_protocols=CHAT_ACTIVITY_SOURCE_PROTOCOLS,
            models=("selector-unresolved",),
            status="selector_error",
        ),
    )
    assert unresolved.summary.messages_sent == 1
    assert unresolved.summary.model_steps == 1
    assert unresolved.summary.provider_spend_usd is None


@pytest.mark.asyncio
async def test_overview_uses_request_time_user_attribution_after_key_reassignment(
    activity_env: ActivityEnv,
) -> None:
    start, end = await seed_activity(activity_env)
    key = await activity_env.session.get(
        OrganizationApiKey,
        activity_env.assigned_key_id,
    )
    assert key is not None
    key.attributed_to_user_id = None
    await activity_env.session.commit()

    overview = await activity_env.service.overview(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        filters=RoutingActivityFilters(
            start=start,
            end=end,
            bucket_seconds=1800,
            source_protocols=SUPPORTED_ACTIVITY_SOURCE_PROTOCOLS,
            user_ids=(activity_env.user_id,),
        ),
    )

    assert overview.summary.model_steps == 3
    assigned = next(
        item
        for item in overview.api_keys
        if item.api_key_id == activity_env.assigned_key_id
    )
    assert assigned.assigned_user_id == activity_env.user_id
    assert assigned.assigned_user_name == "Activity Owner"
    options = await activity_env.service.filter_options(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        start=start,
        end=end,
        source_protocols=CHAT_ACTIVITY_SOURCE_PROTOCOLS,
    )
    assert [user.id for user in options.users] == [activity_env.user_id]
    key_option = next(
        item for item in options.api_keys if item.id == activity_env.assigned_key_id
    )
    assert key_option.assigned_user_id is None

    people_keys = await activity_env.service.people_keys(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        filters=RoutingActivityModelsFilters(
            start=start,
            end=end,
            source_protocols=CHAT_ACTIVITY_SOURCE_PROTOCOLS,
        ),
    )
    person = next(
        identity
        for identity in people_keys.identities
        if identity.user_id == activity_env.user_id
    )
    assert [item.id for item in person.api_keys] == [activity_env.assigned_key_id]
    assert person.model_steps == 2


@pytest.mark.asyncio
async def test_overview_segments_spend_by_provider_key_source(
    activity_env: ActivityEnv,
) -> None:
    start = datetime(2026, 7, 26, tzinfo=UTC)
    activity_env.session.add_all(
        [
            make_request(
                activity_env,
                suffix="managed-1",
                received_at=start,
                provider_key_source="managed",
                input_tokens=10,
                cache_write_tokens=5,
                total_tokens=15,
                cost="0.30",
            ),
            make_request(
                activity_env,
                suffix="subscription-1",
                received_at=start + timedelta(minutes=1),
                provider_key_source="subscription",
                input_tokens=100,
                cache_write_tokens=50,
                total_tokens=150,
                cost="1.00",
            ),
            make_request(
                activity_env,
                suffix="subscription-2",
                received_at=start + timedelta(minutes=2),
                provider_key_source="subscription",
                input_tokens=20,
                total_tokens=20,
                cost="0.25",
            ),
            # Requests that failed before a provider was chosen, plus rows
            # recorded before key sources were reported, group under null.
            make_request(
                activity_env,
                suffix="unknown-1",
                received_at=start + timedelta(minutes=3),
                total_tokens=1,
                cost=None,
                pricing_known=False,
            ),
        ]
    )
    await activity_env.session.commit()

    overview = await activity_env.service.overview(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        filters=RoutingActivityFilters(
            start=start,
            end=start + timedelta(hours=1),
            bucket_seconds=1800,
            source_protocols=CHAT_ACTIVITY_SOURCE_PROTOCOLS,
        ),
    )

    segments = {item.key_source: item for item in overview.key_sources}
    assert set(segments) == {"managed", "subscription", None}

    subscription = segments["subscription"]
    assert subscription.model_steps == 2
    assert Decimal(subscription.provider_spend_usd or "0") == Decimal("1.25")
    assert subscription.provider_input_tokens == 120
    assert subscription.provider_cache_write_tokens == 50
    assert subscription.priced_model_steps == 2

    assert Decimal(segments["managed"].provider_spend_usd or "0") == Decimal("0.30")
    assert segments["managed"].model_steps == 1

    assert segments[None].model_steps == 1
    assert segments[None].provider_spend_usd is None
    assert segments[None].unpriced_model_steps == 1

    # Highest imputed spend first, so the dominant payment path leads.
    assert [item.key_source for item in overview.key_sources][0] == "subscription"


@pytest.mark.asyncio
async def test_overview_filters_to_one_provider_key_source(
    activity_env: ActivityEnv,
) -> None:
    start = datetime(2026, 7, 26, tzinfo=UTC)
    activity_env.session.add_all(
        [
            make_request(
                activity_env,
                suffix="filter-managed",
                received_at=start,
                provider_key_source="managed",
                total_tokens=10,
                cost="0.10",
            ),
            make_request(
                activity_env,
                suffix="filter-subscription",
                received_at=start + timedelta(minutes=1),
                provider_key_source="subscription",
                total_tokens=90,
                cost="0.90",
            ),
        ]
    )
    await activity_env.session.commit()

    overview = await activity_env.service.overview(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        filters=RoutingActivityFilters(
            start=start,
            end=start + timedelta(hours=1),
            bucket_seconds=1800,
            source_protocols=CHAT_ACTIVITY_SOURCE_PROTOCOLS,
            key_source="subscription",
        ),
    )

    assert overview.summary.model_steps == 1
    assert overview.summary.provider_total_tokens == 90
    assert Decimal(overview.summary.provider_spend_usd or "0") == Decimal("0.90")
    assert [item.key_source for item in overview.key_sources] == ["subscription"]
