from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select

from agent_host.application import (
    SUPPORTED_ACTIVITY_SOURCE_PROTOCOLS,
    OrganizationAccessError,
    OrganizationPermissionError,
    RoutingActivityFilters,
    RoutingActivityModelsFilters,
    RoutingToolSkillInventoryQuery,
)
from agent_host.db import OrganizationMembership
from agent_host.domain import OrganizationRole

from routing_activity_test_support import (
    ActivityEnv,
    activity_env as activity_env,
    make_request,
    make_tool_skill_event,
)

CHAT_ACTIVITY_SOURCE_PROTOCOLS = ("openai_chat",)


@pytest.mark.asyncio
async def test_models_aggregates_activity_and_true_adjacent_transitions(
    activity_env: ActivityEnv,
) -> None:
    start = datetime(2026, 7, 14, tzinfo=UTC)
    common = {
        "api_key_id": activity_env.assigned_key_id,
        "attributed_user_id": activity_env.user_id,
        "cost": "0.001",
        "total_tokens": 100,
    }
    activity_env.session.add_all(
        [
            make_request(
                activity_env,
                suffix="model-a-1",
                received_at=start,
                conversation_id="conversation-a",
                provider_latency_ms=100,
                **common,
            ),
            make_request(
                activity_env,
                suffix="model-a-2",
                received_at=start + timedelta(seconds=1),
                conversation_id="conversation-a",
                request_kind="tool_continuation",
                provider_latency_ms=200,
                **common,
            ),
            make_request(
                activity_env,
                suffix="model-a-3",
                received_at=start + timedelta(seconds=2),
                conversation_id="conversation-a",
                request_kind="tool_continuation",
                model="anthropic/claude-fable-5",
                provider="anthropic",
                provider_latency_ms=300,
                **common,
            ),
            make_request(
                activity_env,
                suffix="model-a-4",
                received_at=start + timedelta(seconds=3),
                conversation_id="conversation-a",
                status="provider_error",
                provider_latency_ms=400,
                **common,
            ),
            make_request(
                activity_env,
                suffix="model-b-1",
                received_at=start + timedelta(minutes=1),
                conversation_id="conversation-b",
                provider_latency_ms=150,
                **common,
            ),
            make_request(
                activity_env,
                suffix="model-b-2",
                received_at=start + timedelta(minutes=1, seconds=1),
                conversation_id="conversation-b",
                model="anthropic/claude-fable-5",
                provider="anthropic",
                provider_latency_ms=325,
                **common,
            ),
            make_request(
                activity_env,
                suffix="model-c-1",
                received_at=start + timedelta(minutes=2),
                conversation_id="conversation-c",
                provider_latency_ms=175,
                **common,
            ),
            make_request(
                activity_env,
                suffix="model-no-conversation",
                received_at=start + timedelta(minutes=3),
                has_conversation=False,
                model="fireworks/deepseek-ai/DeepSeek-V4-Flash",
                provider="fireworks",
                provider_latency_ms=500,
                **common,
            ),
            make_request(
                activity_env,
                suffix="model-selector-error",
                received_at=start + timedelta(minutes=4),
                status="selector_error",
                model=None,
                provider=None,
                input_tokens=None,
                cache_read_tokens=None,
                cache_write_tokens=None,
                output_tokens=None,
                total_tokens=None,
                cost=None,
                pricing_known=False,
                api_key_id=activity_env.assigned_key_id,
                attributed_user_id=activity_env.user_id,
            ),
        ]
    )
    await activity_env.session.commit()

    activity = await activity_env.service.models(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        filters=RoutingActivityModelsFilters(
            start=start,
            end=start + timedelta(hours=1),
            source_protocols=CHAT_ACTIVITY_SOURCE_PROTOCOLS,
        ),
    )

    assert activity.summary.model_steps == 9
    assert activity.summary.observed_conversations == 3
    assert activity.summary.switched_conversations == 2
    assert activity.summary.model_switches == 3
    assert activity.summary.cross_provider_switches == 3

    models = {(item.provider, item.model): item for item in activity.models}
    openai = models[("openai", "openai/gpt-5.6-sol")]
    assert openai.model_steps == 5
    assert openai.provider_total_tokens == 500
    assert Decimal(openai.provider_spend_usd or "0") == Decimal("0.005")
    assert openai.provider_latency_p95_ms == 400
    assert openai.non_completed_steps == 1
    anthropic = models[("anthropic", "anthropic/claude-fable-5")]
    assert anthropic.model_steps == 2
    assert anthropic.provider_latency_p95_ms == 325
    assert models[(None, "selector-unresolved")].non_completed_steps == 1

    transitions = {
        (item.from_model, item.to_model): item for item in activity.transitions
    }
    upshift = transitions[("openai/gpt-5.6-sol", "anthropic/claude-fable-5")]
    assert upshift.occurrences == 2
    assert upshift.conversations == 2
    assert upshift.tool_continuations == 1
    assert (
        transitions[("anthropic/claude-fable-5", "openai/gpt-5.6-sol")].occurrences == 1
    )

    anthropic_only = await activity_env.service.models(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        filters=RoutingActivityModelsFilters(
            start=start,
            end=start + timedelta(hours=1),
            source_protocols=CHAT_ACTIVITY_SOURCE_PROTOCOLS,
            models=("anthropic/claude-fable-5",),
        ),
    )
    assert anthropic_only.summary.model_steps == 2
    assert anthropic_only.summary.model_switches == 2
    assert anthropic_only.summary.switched_conversations == 2
    assert len(anthropic_only.transitions) == 1


@pytest.mark.asyncio
async def test_activity_splits_routes_by_thinking_level(
    activity_env: ActivityEnv,
) -> None:
    start = datetime(2026, 7, 14, tzinfo=UTC)
    common = {
        "api_key_id": activity_env.assigned_key_id,
        "attributed_user_id": activity_env.user_id,
        "conversation_id": "conversation-levels",
        "cost": "0.001",
        "total_tokens": 100,
    }
    steps = (
        ("high", "openai/gpt-5.6-sol", "openai", 100),
        ("low", "openai/gpt-5.6-sol", "openai", 200),
        ("low", "openai/gpt-5.6-sol", "openai", 300),
        ("medium", "anthropic/claude-fable-5", "anthropic", 400),
        (None, "anthropic/claude-fable-5", "anthropic", 500),
    )
    activity_env.session.add_all(
        [
            make_request(
                activity_env,
                suffix=f"level-{index}",
                received_at=start + timedelta(seconds=index),
                thinking_level=thinking_level,
                model=model,
                provider=provider,
                provider_latency_ms=latency,
                **common,
            )
            for index, (thinking_level, model, provider, latency) in enumerate(steps)
        ]
    )
    await activity_env.session.commit()
    filters = RoutingActivityModelsFilters(
        start=start,
        end=start + timedelta(hours=1),
        source_protocols=CHAT_ACTIVITY_SOURCE_PROTOCOLS,
    )

    activity = await activity_env.service.models(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        filters=filters,
    )

    rows = {(item.model, item.thinking_level): item for item in activity.models}
    assert {key: item.model_steps for key, item in rows.items()} == {
        ("openai/gpt-5.6-sol", "high"): 1,
        ("openai/gpt-5.6-sol", "low"): 2,
        ("anthropic/claude-fable-5", "medium"): 1,
        ("anthropic/claude-fable-5", None): 1,
    }
    assert rows[("openai/gpt-5.6-sol", "low")].provider_latency_p95_ms == 300
    assert activity.summary.model_switches == 1
    assert activity.summary.thinking_level_switches == 2
    assert activity.summary.cross_provider_switches == 1
    assert activity.summary.switched_conversations == 1
    assert {
        (
            item.from_model,
            item.from_thinking_level,
            item.to_model,
            item.to_thinking_level,
        ): item.occurrences
        for item in activity.transitions
    } == {
        ("openai/gpt-5.6-sol", "high", "openai/gpt-5.6-sol", "low"): 1,
        ("openai/gpt-5.6-sol", "low", "anthropic/claude-fable-5", "medium"): 1,
        ("anthropic/claude-fable-5", "medium", "anthropic/claude-fable-5", None): 1,
    }

    overview = await activity_env.service.overview(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        filters=RoutingActivityFilters(
            start=start,
            end=start + timedelta(hours=1),
            bucket_seconds=3600,
            source_protocols=CHAT_ACTIVITY_SOURCE_PROTOCOLS,
        ),
    )
    assert {
        (point.model, point.thinking_level): point.model_steps
        for point in overview.series
    } == {key: item.model_steps for key, item in rows.items()}
    assert (overview.model_mix[0].model, overview.model_mix[0].thinking_level) == (
        "openai/gpt-5.6-sol",
        "low",
    )

    people = await activity_env.service.people_keys(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        filters=filters,
    )
    assert {
        (item.model, item.thinking_level): item.model_steps
        for item in people.identities[0].model_mix
    } == {key: item.model_steps for key, item in rows.items()}


@pytest.mark.asyncio
async def test_models_separate_shared_conversation_ids_by_attributed_user(
    activity_env: ActivityEnv,
) -> None:
    start = datetime(2026, 7, 14, tzinfo=UTC)
    common = {
        "api_key_id": activity_env.assigned_key_id,
        "conversation_id": "shared-client-conversation",
        "cost": "0.001",
        "total_tokens": 100,
    }
    activity_env.session.add_all(
        [
            make_request(
                activity_env,
                suffix="person-a-first",
                received_at=start,
                attributed_user_id=activity_env.user_id,
                **common,
            ),
            make_request(
                activity_env,
                suffix="person-b-first",
                received_at=start + timedelta(seconds=1),
                attributed_user_id=activity_env.other_user_id,
                model="anthropic/claude-fable-5",
                provider="anthropic",
                **common,
            ),
            make_request(
                activity_env,
                suffix="person-a-second",
                received_at=start + timedelta(seconds=2),
                attributed_user_id=activity_env.user_id,
                **common,
            ),
            make_request(
                activity_env,
                suffix="person-b-second",
                received_at=start + timedelta(seconds=3),
                attributed_user_id=activity_env.other_user_id,
                model="anthropic/claude-fable-5",
                provider="anthropic",
                **common,
            ),
        ]
    )
    await activity_env.session.commit()

    activity = await activity_env.service.models(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        filters=RoutingActivityModelsFilters(
            start=start,
            end=start + timedelta(hours=1),
            source_protocols=CHAT_ACTIVITY_SOURCE_PROTOCOLS,
        ),
    )

    assert activity.summary.observed_conversations == 2
    assert activity.summary.switched_conversations == 0
    assert activity.summary.model_switches == 0
    assert activity.summary.cross_provider_switches == 0
    assert activity.transitions == ()


@pytest.mark.asyncio
async def test_models_activity_savings_vs_most_expensive_model(
    activity_env: ActivityEnv,
) -> None:
    """Per-model savings replays each conversation as if the most expensive
    enabled model had served every turn sticky, with prompt caching applied.
    Benchmark-served turns are replayed too and can report negative savings."""
    # Expand the fixture router to include both a cheap (gpt-4.1-mini,
    # input=$0.4/MTok) and an expensive (claude-sonnet-4-6, input=$3/MTok) model.
    await activity_env.router_service.update_router(
        activity_env.session,
        activity_env.organization_id,
        activity_env.router_id,
        user_id=activity_env.user_id,
        name="Activity Router",
        enabled_models=["openai/gpt-5.6-sol", "anthropic/claude-fable-5"],
        provider_keys={"openai": "sk-openai", "anthropic": "sk-anthropic"},
    )

    start = datetime(2026, 7, 14, tzinfo=UTC)
    activity_env.session.add_all(
        [
            make_request(
                activity_env,
                suffix="cheap-1",
                received_at=start,
                conversation_id="conversation-1",
                model="openai/gpt-5.6-sol",
                provider="openai",
                input_tokens=100_000,
                cache_read_tokens=0,
                cache_write_tokens=0,
                output_tokens=10_000,
                total_tokens=110_000,
                cost="0.056",
                benchmark_replay_cost_usd="0.525",
            ),
            make_request(
                activity_env,
                suffix="expensive-1",
                received_at=start + timedelta(seconds=1),
                conversation_id="conversation-1",
                model="anthropic/claude-fable-5",
                model_switched=True,
                provider="anthropic",
                input_tokens=100_000,
                cache_read_tokens=0,
                cache_write_tokens=0,
                output_tokens=10_000,
                total_tokens=110_000,
                cost="0.45",
                benchmark_replay_cost_usd="0.18",
            ),
            make_request(
                activity_env,
                suffix="cheap-unpriced",
                received_at=start + timedelta(seconds=2),
                model="openai/gpt-5.6-sol",
                provider="openai",
                input_tokens=1_000_000,
                output_tokens=100_000,
                total_tokens=1_100_000,
                cost=None,
                pricing_known=False,
            ),
        ]
    )
    await activity_env.session.commit()

    activity = await activity_env.service.models(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        filters=RoutingActivityModelsFilters(
            start=start,
            end=start + timedelta(hours=1),
            source_protocols=CHAT_ACTIVITY_SOURCE_PROTOCOLS,
            router_id=activity_env.router_id,
        ),
    )
    models = {item.model: item for item in activity.models}

    cheap = models["openai/gpt-5.6-sol"]
    expensive = models["anthropic/claude-fable-5"]

    # Turn 1 is a cold conversation start: a sticky sonnet would have written
    # all 100k prompt tokens at its cache-write rate ($3.75/MTok) and produced
    # the 10k outputs at $15/MTok: $0.525 against $0.056 actually spent. The
    # unpriced request's much larger token count must not inflate the estimate.
    assert cheap.unpriced_model_steps == 1
    assert cheap.savings_vs_most_expensive_usd is not None
    assert Decimal(cheap.savings_vs_most_expensive_usd) == Decimal("0.469")

    # Turn 2 switched back onto sonnet and billed 100k uncached input, but a
    # sticky sonnet would have read that prefix warm ($0.3/MTok): $0.18
    # against $0.45 spent. The replay charges that switch-back overspend
    # instead of reporting $0.
    assert expensive.savings_vs_most_expensive_usd is not None
    assert Decimal(expensive.savings_vs_most_expensive_usd) == Decimal("-0.27")

    # Overview and Models use the same per-router, known-priced calculation.
    assert Decimal(activity.summary.savings_vs_most_expensive_usd or "0") == Decimal(
        "0.199"
    )
    overview = await activity_env.service.overview(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        filters=RoutingActivityFilters(
            start=start,
            end=start + timedelta(hours=1),
            bucket_seconds=1800,
            source_protocols=CHAT_ACTIVITY_SOURCE_PROTOCOLS,
            router_id=activity_env.router_id,
        ),
    )
    assert Decimal(overview.summary.savings_vs_most_expensive_usd or "0") == Decimal(
        "0.199"
    )


@pytest.mark.asyncio
async def test_benchmark_model_never_reports_positive_savings(
    activity_env: ActivityEnv,
) -> None:
    await activity_env.router_service.update_router(
        activity_env.session,
        activity_env.organization_id,
        activity_env.router_id,
        user_id=activity_env.user_id,
        name="Activity Router",
        enabled_models=["openai/gpt-5.6-sol", "anthropic/claude-fable-5"],
        provider_keys={"openai": "sk-openai", "anthropic": "sk-anthropic"},
    )

    start = datetime(2026, 7, 14, tzinfo=UTC)
    activity_env.session.add_all(
        [
            make_request(
                activity_env,
                suffix="benchmark-positive-savings",
                received_at=start,
                model="anthropic/claude-fable-5",
                provider="anthropic",
                cost="0.45",
                benchmark_replay_cost_usd="0.60",
                benchmark_model_id="anthropic/claude-fable-5",
            ),
            # A continuation on the benchmark whose actual cache writes exceed
            # the replay's prompt-growth guess (the provider re-wrote the
            # prefix for reasons unrelated to routing). The sticky replay
            # would have paid the same bill, so the shortfall is estimator
            # drift, not overspend.
            make_request(
                activity_env,
                suffix="benchmark-continuation-drift",
                received_at=start + timedelta(seconds=1),
                model="anthropic/claude-fable-5",
                provider="anthropic",
                cost="0.50",
                benchmark_replay_cost_usd="0.40",
                benchmark_model_id="anthropic/claude-fable-5",
            ),
            # A switch back onto the benchmark after a cheaper model served
            # the conversation: the sticky replay kept its cache warm, the
            # actual step rebuilt it, and that overspend is real.
            make_request(
                activity_env,
                suffix="benchmark-switch-back",
                received_at=start + timedelta(seconds=2),
                model="anthropic/claude-fable-5",
                provider="anthropic",
                cost="1.09",
                benchmark_replay_cost_usd="0.05",
                benchmark_model_id="anthropic/claude-fable-5",
                model_switched=True,
            ),
        ]
    )
    await activity_env.session.commit()

    activity = await activity_env.service.models(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        filters=RoutingActivityModelsFilters(
            start=start,
            end=start + timedelta(hours=1),
            source_protocols=CHAT_ACTIVITY_SOURCE_PROTOCOLS,
            router_id=activity_env.router_id,
        ),
    )

    assert activity.models[0].model == "anthropic/claude-fable-5"
    # The replay's $0.15 apparent savings and the continuation's $0.10
    # shortfall are both discarded; only the $1.04 switch-back rebuild stays.
    assert Decimal(activity.models[0].savings_vs_most_expensive_usd or "0") == Decimal(
        "-1.04"
    )
    assert Decimal(activity.summary.savings_vs_most_expensive_usd or "0") == Decimal(
        "-1.04"
    )


@pytest.mark.asyncio
async def test_models_activity_savings_unpriced_row_reports_none(
    activity_env: ActivityEnv,
) -> None:
    """Rows with no known-priced activity, including the benchmark, report None."""
    await activity_env.router_service.update_router(
        activity_env.session,
        activity_env.organization_id,
        activity_env.router_id,
        user_id=activity_env.user_id,
        name="Activity Router",
        enabled_models=["openai/gpt-5.6-sol", "anthropic/claude-fable-5"],
        provider_keys={"openai": "sk-openai", "anthropic": "sk-anthropic"},
    )

    start = datetime(2026, 7, 14, tzinfo=UTC)
    activity_env.session.add_all(
        [
            make_request(
                activity_env,
                suffix="cheap-1",
                received_at=start,
                conversation_id="conversation-1",
                model="openai/gpt-5.6-sol",
                provider="openai",
                input_tokens=100_000,
                output_tokens=10_000,
                total_tokens=110_000,
                cost="0.056",
                benchmark_replay_cost_usd="0.525",
            ),
            make_request(
                activity_env,
                suffix="expensive-unpriced",
                received_at=start + timedelta(seconds=1),
                model="anthropic/claude-fable-5",
                provider="anthropic",
                input_tokens=100_000,
                output_tokens=10_000,
                total_tokens=110_000,
                cost=None,
                pricing_known=False,
            ),
            make_request(
                activity_env,
                suffix="selector-error",
                received_at=start + timedelta(seconds=2),
                status="selector_error",
                model=None,
                provider=None,
                input_tokens=None,
                cache_read_tokens=None,
                cache_write_tokens=None,
                output_tokens=None,
                total_tokens=None,
                cost=None,
                pricing_known=False,
            ),
        ]
    )
    await activity_env.session.commit()

    activity = await activity_env.service.models(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        filters=RoutingActivityModelsFilters(
            start=start,
            end=start + timedelta(hours=1),
            source_protocols=CHAT_ACTIVITY_SOURCE_PROTOCOLS,
            router_id=activity_env.router_id,
        ),
    )
    models = {item.model: item for item in activity.models}
    assert models["anthropic/claude-fable-5"].savings_vs_most_expensive_usd is None
    assert models["selector-unresolved"].savings_vs_most_expensive_usd is None
    assert Decimal(activity.summary.savings_vs_most_expensive_usd or "0") == Decimal(
        "0.469"
    )


@pytest.mark.asyncio
async def test_activity_savings_uses_each_requests_router_benchmark(
    activity_env: ActivityEnv,
) -> None:
    await activity_env.router_service.update_router(
        activity_env.session,
        activity_env.organization_id,
        activity_env.router_id,
        user_id=activity_env.user_id,
        name="Activity Router",
        enabled_models=["openai/gpt-5.6-sol", "anthropic/claude-fable-5"],
        provider_keys={"openai": "sk-openai", "anthropic": "sk-anthropic"},
    )
    cheap_only_router = await activity_env.router_service.create_router(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        name="Cheap Only Router",
        enabled_models=["openai/gpt-5.6-sol"],
        provider_keys={"openai": "sk-openai"},
    )

    start = datetime(2026, 7, 14, tzinfo=UTC)
    usage = {
        "model": "openai/gpt-5.6-sol",
        "provider": "openai",
        "input_tokens": 100_000,
        "output_tokens": 10_000,
        "total_tokens": 110_000,
        "cost": "0.056",
    }
    activity_env.session.add_all(
        [
            make_request(
                activity_env,
                suffix="multi-model-router",
                received_at=start,
                router_id=activity_env.router_id,
                benchmark_replay_cost_usd="0.525",
                **usage,
            ),
            make_request(
                activity_env,
                suffix="cheap-only-router",
                received_at=start + timedelta(seconds=1),
                router_id=cheap_only_router.id,
                benchmark_replay_cost_usd="0.056",
                **usage,
            ),
        ]
    )
    await activity_env.session.commit()

    activity = await activity_env.service.models(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        filters=RoutingActivityModelsFilters(
            start=start,
            end=start + timedelta(hours=1),
            source_protocols=CHAT_ACTIVITY_SOURCE_PROTOCOLS,
        ),
    )

    # Only the request on the multi-model router saves $0.469. The cheap-only
    # router replays against its own enabled model: a sticky gpt-4.1-mini would
    # have billed the same cold prompt at its own rates, so it contributes $0.
    assert Decimal(activity.models[0].savings_vs_most_expensive_usd or "0") == Decimal(
        "0.469"
    )
    assert Decimal(activity.summary.savings_vs_most_expensive_usd or "0") == Decimal(
        "0.469"
    )


@pytest.mark.asyncio
async def test_activity_savings_benchmark_uses_highest_output_rate(
    activity_env: ActivityEnv,
) -> None:
    await activity_env.router_service.update_router(
        activity_env.session,
        activity_env.organization_id,
        activity_env.router_id,
        user_id=activity_env.user_id,
        name="Activity Router",
        enabled_models=[
            "deepseek-ai/DeepSeek-V4-Pro-0813",
            "zai-org/GLM-5.2",
        ],
        provider_keys={"fireworks": "sk-fireworks"},
    )

    start = datetime(2026, 7, 14, tzinfo=UTC)
    activity_env.session.add(
        make_request(
            activity_env,
            suffix="highest-output-rate-benchmark",
            received_at=start,
            model="deepseek-ai/DeepSeek-V4-Pro-0813",
            provider="fireworks",
            input_tokens=1_000,
            output_tokens=100_000,
            total_tokens=101_000,
            cost="0.34974",
            benchmark_replay_cost_usd="0.44140",
        )
    )
    await activity_env.session.commit()

    activity = await activity_env.service.models(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        filters=RoutingActivityModelsFilters(
            start=start,
            end=start + timedelta(hours=1),
            source_protocols=CHAT_ACTIVITY_SOURCE_PROTOCOLS,
            router_id=activity_env.router_id,
        ),
    )

    # DeepSeek has higher input pricing ($1.74 vs $1.40/MTok), but GLM has
    # higher output pricing ($4.40 vs $3.48/MTok) and is the benchmark.
    assert activity.models[0].savings_vs_most_expensive_usd is not None
    assert Decimal(activity.models[0].savings_vs_most_expensive_usd) == Decimal(
        "0.09166"
    )


@pytest.mark.asyncio
async def test_activity_savings_breaks_output_rate_ties_by_input_rate(
    activity_env: ActivityEnv,
) -> None:
    await activity_env.router_service.update_router(
        activity_env.session,
        activity_env.organization_id,
        activity_env.router_id,
        user_id=activity_env.user_id,
        name="Activity Router",
        enabled_models=[
            "openai/gpt-5.6-sol",
            "openai/gpt-5.6-terra",
            "anthropic/claude-fable-5",
        ],
        provider_keys={"openai": "sk-openai", "anthropic": "sk-anthropic"},
    )

    start = datetime(2026, 7, 14, tzinfo=UTC)
    activity_env.session.add(
        make_request(
            activity_env,
            suffix="output-rate-tie",
            received_at=start,
            model="openai/gpt-5.6-sol",
            provider="openai",
            input_tokens=100_000,
            output_tokens=10_000,
            total_tokens=110_000,
            cost="0.056",
            benchmark_replay_cost_usd="0.525",
        )
    )
    await activity_env.session.commit()

    activity = await activity_env.service.models(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        filters=RoutingActivityModelsFilters(
            start=start,
            end=start + timedelta(hours=1),
            source_protocols=CHAT_ACTIVITY_SOURCE_PROTOCOLS,
            router_id=activity_env.router_id,
        ),
    )

    # Terra and Sonnet both cost $15/MTok output. Sonnet's input rate is
    # higher ($3 vs $2.50/MTok), so it is the benchmark: the cold 100k prompt
    # writes at $3.75/MTok (terra would write at $3.125) and yields $0.469.
    assert activity.models[0].savings_vs_most_expensive_usd is not None
    assert Decimal(activity.models[0].savings_vs_most_expensive_usd) == Decimal("0.469")


@pytest.mark.asyncio
async def test_activity_savings_uses_fast_mode_benchmark_pricing(
    activity_env: ActivityEnv,
) -> None:
    await activity_env.router_service.update_router(
        activity_env.session,
        activity_env.organization_id,
        activity_env.router_id,
        user_id=activity_env.user_id,
        name="Activity Router",
        enabled_models=["openai/gpt-5.6-sol", "openai/gpt-5.6-terra"],
        provider_keys={"openai": "sk-openai"},
        fast_models=["openai/gpt-5.6-terra"],
    )

    start = datetime(2026, 7, 14, tzinfo=UTC)
    activity_env.session.add(
        make_request(
            activity_env,
            suffix="fast-mode-benchmark",
            received_at=start,
            model="openai/gpt-5.6-sol",
            provider="openai",
            input_tokens=100_000,
            output_tokens=10_000,
            total_tokens=110_000,
            cost="0.056",
            benchmark_replay_cost_usd="0.925",
        )
    )
    await activity_env.session.commit()

    activity = await activity_env.service.models(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        filters=RoutingActivityModelsFilters(
            start=start,
            end=start + timedelta(hours=1),
            source_protocols=CHAT_ACTIVITY_SOURCE_PROTOCOLS,
            router_id=activity_env.router_id,
        ),
    )

    # Terra fast writes the cold 100k prompt at $6.25/MTok and prices outputs
    # at $30/MTok, so the replay costs $0.925 instead of the $0.056 spent.
    # Standard Terra would yield only $0.4065 savings and must not be used for
    # a fast-enabled link.
    assert activity.models[0].savings_vs_most_expensive_usd is not None
    assert Decimal(activity.models[0].savings_vs_most_expensive_usd) == Decimal("0.869")


@pytest.mark.asyncio
async def test_activity_savings_replays_conversation_cache_warmth(
    activity_env: ActivityEnv,
) -> None:
    """Continuation turns bill the benchmark's cached rate on the depth the
    conversation already reached; a gap past the cache freshness window
    restarts the replay cold."""
    await activity_env.router_service.update_router(
        activity_env.session,
        activity_env.organization_id,
        activity_env.router_id,
        user_id=activity_env.user_id,
        name="Activity Router",
        enabled_models=["openai/gpt-5.6-sol", "anthropic/claude-fable-5"],
        provider_keys={"openai": "sk-openai", "anthropic": "sk-anthropic"},
    )

    start = datetime(2026, 7, 14, tzinfo=UTC)
    common = {
        "conversation_id": "conversation-replay",
        "model": "openai/gpt-5.6-sol",
        "provider": "openai",
        "output_tokens": 10_000,
    }
    activity_env.session.add_all(
        [
            # Cold start: sonnet writes 100k at $3.75/MTok + 10k out at $15.
            # Hypothetical $0.525 - $0.056 = $0.469.
            make_request(
                activity_env,
                suffix="replay-1",
                received_at=start,
                input_tokens=100_000,
                cache_read_tokens=0,
                cache_write_tokens=0,
                total_tokens=110_000,
                cost="0.056",
                benchmark_replay_cost_usd="0.525",
                **common,
            ),
            # Warm continuation to 110k depth: 100k reads at $0.3/MTok, the
            # 10k delta writes at $3.75/MTok, 10k out at $15.
            # Hypothetical $0.2175 - $0.0295 = $0.188.
            make_request(
                activity_env,
                suffix="replay-2",
                received_at=start + timedelta(seconds=60),
                input_tokens=10_000,
                cache_read_tokens=95_000,
                cache_write_tokens=5_000,
                total_tokens=120_000,
                cost="0.0295",
                benchmark_replay_cost_usd="0.2175",
                **common,
            ),
            # Six minutes later the cache freshness window (5 min) has lapsed:
            # a sticky sonnet would also restart cold, writing all 120k at
            # $3.75/MTok. Hypothetical $0.60 - $0.064 = $0.536.
            make_request(
                activity_env,
                suffix="replay-3",
                received_at=start + timedelta(minutes=7),
                input_tokens=120_000,
                cache_read_tokens=0,
                cache_write_tokens=0,
                total_tokens=130_000,
                cost="0.064",
                benchmark_replay_cost_usd="0.60",
                **common,
            ),
        ]
    )
    await activity_env.session.commit()

    activity = await activity_env.service.models(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        filters=RoutingActivityModelsFilters(
            start=start,
            end=start + timedelta(hours=1),
            source_protocols=CHAT_ACTIVITY_SOURCE_PROTOCOLS,
            router_id=activity_env.router_id,
        ),
    )

    models = {item.model: item for item in activity.models}
    cheap = models["openai/gpt-5.6-sol"]
    assert cheap.savings_vs_most_expensive_usd is not None
    assert Decimal(cheap.savings_vs_most_expensive_usd) == Decimal("1.193")
    assert Decimal(activity.summary.savings_vs_most_expensive_usd or "0") == Decimal(
        "1.193"
    )


@pytest.mark.asyncio
async def test_activity_savings_route_filter_preserves_replay_context(
    activity_env: ActivityEnv,
) -> None:
    """Route filters select savings rows without hiding intervening turns from replay."""
    await activity_env.router_service.update_router(
        activity_env.session,
        activity_env.organization_id,
        activity_env.router_id,
        user_id=activity_env.user_id,
        name="Activity Router",
        enabled_models=["openai/gpt-5.6-sol", "anthropic/claude-fable-5"],
        provider_keys={"openai": "sk-openai", "anthropic": "sk-anthropic"},
    )

    start = datetime(2026, 7, 14, tzinfo=UTC)
    common = {
        "conversation_id": "conversation-filtered-replay",
        "output_tokens": 10_000,
    }
    activity_env.session.add_all(
        [
            make_request(
                activity_env,
                suffix="filtered-replay-1",
                received_at=start,
                model="openai/gpt-5.6-sol",
                provider="openai",
                input_tokens=100_000,
                total_tokens=110_000,
                cost="0.056",
                benchmark_replay_cost_usd="0.525",
                **common,
            ),
            make_request(
                activity_env,
                suffix="filtered-replay-2",
                received_at=start + timedelta(minutes=4),
                model="anthropic/claude-fable-5",
                provider="anthropic",
                input_tokens=110_000,
                total_tokens=120_000,
                cost="0.48",
                benchmark_replay_cost_usd="0.48",
                **common,
            ),
            make_request(
                activity_env,
                suffix="filtered-replay-3",
                received_at=start + timedelta(minutes=6),
                model="openai/gpt-5.6-sol",
                provider="openai",
                input_tokens=120_000,
                total_tokens=130_000,
                cost="0.064",
                benchmark_replay_cost_usd="0.2205",
                **common,
            ),
        ]
    )
    await activity_env.session.commit()

    activity = await activity_env.service.models(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        filters=RoutingActivityModelsFilters(
            start=start,
            end=start + timedelta(hours=1),
            source_protocols=CHAT_ACTIVITY_SOURCE_PROTOCOLS,
            router_id=activity_env.router_id,
            models=("openai/gpt-5.6-sol",),
        ),
    )

    assert len(activity.models) == 1
    cheap = activity.models[0]
    assert cheap.model == "openai/gpt-5.6-sol"
    assert cheap.savings_vs_most_expensive_usd is not None
    # The filtered-out sonnet turn keeps turn 3 warm: 110k cached + 10k fresh.
    assert Decimal(cheap.savings_vs_most_expensive_usd) == Decimal("0.6255")
    assert Decimal(activity.summary.savings_vs_most_expensive_usd or "0") == Decimal(
        "0.6255"
    )

    overview = await activity_env.service.overview(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        filters=RoutingActivityFilters(
            start=start,
            end=start + timedelta(hours=1),
            bucket_seconds=1800,
            source_protocols=CHAT_ACTIVITY_SOURCE_PROTOCOLS,
            router_id=activity_env.router_id,
            models=("openai/gpt-5.6-sol",),
        ),
    )
    assert Decimal(overview.summary.savings_vs_most_expensive_usd or "0") == Decimal(
        "0.6255"
    )


@pytest.mark.asyncio
async def test_overview_rejects_invalid_ranges_and_nonmembers(
    activity_env: ActivityEnv,
) -> None:
    start = datetime(2026, 7, 14, tzinfo=UTC)
    with pytest.raises(ValueError, match="later"):
        await activity_env.service.overview(
            activity_env.session,
            activity_env.organization_id,
            user_id=activity_env.user_id,
            filters=RoutingActivityFilters(
                start=start,
                end=start,
                bucket_seconds=3600,
                source_protocols=CHAT_ACTIVITY_SOURCE_PROTOCOLS,
            ),
        )
    with pytest.raises(ValueError, match="bucket"):
        await activity_env.service.overview(
            activity_env.session,
            activity_env.organization_id,
            user_id=activity_env.user_id,
            filters=RoutingActivityFilters(
                start=start,
                end=start + timedelta(hours=1),
                bucket_seconds=123,
                source_protocols=CHAT_ACTIVITY_SOURCE_PROTOCOLS,
            ),
        )
    with pytest.raises(OrganizationAccessError):
        await activity_env.service.overview(
            activity_env.session,
            activity_env.organization_id,
            user_id="usr_not_a_member",
            filters=RoutingActivityFilters(
                start=start,
                end=start + timedelta(hours=1),
                bucket_seconds=3600,
                source_protocols=CHAT_ACTIVITY_SOURCE_PROTOCOLS,
            ),
        )

    membership = (
        await activity_env.session.execute(
            select(OrganizationMembership).where(
                OrganizationMembership.organization_id == activity_env.organization_id,
                OrganizationMembership.user_id == activity_env.user_id,
            )
        )
    ).scalar_one()
    membership.role = OrganizationRole.MEMBER
    await activity_env.session.commit()
    with pytest.raises(OrganizationPermissionError):
        await activity_env.service.overview(
            activity_env.session,
            activity_env.organization_id,
            user_id=activity_env.user_id,
            filters=RoutingActivityFilters(
                start=start,
                end=start + timedelta(hours=1),
                bucket_seconds=3600,
                source_protocols=CHAT_ACTIVITY_SOURCE_PROTOCOLS,
            ),
        )


@pytest.mark.asyncio
async def test_tool_activity_aggregates_live_events_across_protocols(
    activity_env: ActivityEnv,
) -> None:
    start = datetime(2026, 7, 20, tzinfo=UTC)
    requests = [
        make_request(
            activity_env,
            suffix="tool-chat",
            received_at=start + timedelta(minutes=5),
            api_key_id=activity_env.assigned_key_id,
            attributed_user_id=activity_env.user_id,
        ),
        make_request(
            activity_env,
            suffix="tool-responses",
            received_at=start + timedelta(minutes=35),
            source_protocol="openai_responses",
            model="anthropic/claude-opus-4-6",
            provider="anthropic",
            api_key_id=activity_env.assigned_key_id,
            attributed_user_id=activity_env.user_id,
        ),
        make_request(
            activity_env,
            suffix="tool-shared",
            received_at=start + timedelta(minutes=65),
            source_protocol="anthropic_messages",
            api_key_id=activity_env.shared_key_id,
        ),
        make_request(
            activity_env,
            suffix="tool-other-org",
            received_at=start + timedelta(minutes=70),
            organization_id=activity_env.other_organization_id,
        ),
        make_request(
            activity_env,
            suffix="tool-legacy-source",
            received_at=start + timedelta(minutes=75),
            source_protocol="legacy_unknown",
            model="custom/legacy-model",
            provider="custom",
        ),
    ]
    activity_env.session.add_all(requests)
    await activity_env.session.flush()
    activity_env.session.add_all(
        [
            make_tool_skill_event(
                suffix="tool-chat-read",
                request_suffix="tool-chat",
                ordinal=0,
                event_type="tool_call",
                capability_id="Read",
            ),
            make_tool_skill_event(
                suffix="tool-responses-read",
                request_suffix="tool-responses",
                ordinal=0,
                event_type="tool_call",
                capability_id="Read",
            ),
            make_tool_skill_event(
                suffix="tool-responses-patch",
                request_suffix="tool-responses",
                ordinal=1,
                event_type="tool_call",
                capability_id="apply_patch",
            ),
            make_tool_skill_event(
                suffix="tool-shared-read",
                request_suffix="tool-shared",
                ordinal=0,
                event_type="tool_call",
                capability_id="Read",
            ),
            make_tool_skill_event(
                suffix="tool-other-org-read",
                request_suffix="tool-other-org",
                ordinal=0,
                event_type="tool_call",
                capability_id="Read",
            ),
            make_tool_skill_event(
                suffix="tool-legacy-source-read",
                request_suffix="tool-legacy-source",
                ordinal=0,
                event_type="tool_call",
                capability_id="legacy_read",
            ),
        ]
    )
    await activity_env.session.commit()

    chat_options = await activity_env.service.filter_options(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        start=start,
        end=start + timedelta(hours=2),
        source_protocols=CHAT_ACTIVITY_SOURCE_PROTOCOLS,
    )
    assert "anthropic/claude-opus-4-6" not in {item.id for item in chat_options.models}

    all_protocol_options = await activity_env.service.filter_options(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        start=start,
        end=start + timedelta(hours=2),
        source_protocols=SUPPORTED_ACTIVITY_SOURCE_PROTOCOLS,
    )
    assert "anthropic/claude-opus-4-6" in {
        item.id for item in all_protocol_options.models
    }
    assert "anthropic" in all_protocol_options.providers
    assert "custom/legacy-model" not in {
        item.id for item in all_protocol_options.models
    }

    filters = RoutingActivityFilters(
        start=start,
        end=start + timedelta(hours=2),
        bucket_seconds=1800,
        source_protocols=SUPPORTED_ACTIVITY_SOURCE_PROTOCOLS,
    )
    activity = await activity_env.service.tool_skills(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        filters=filters,
        mode="tools",
    )

    assert activity.total_uses == 4
    assert activity.total_items == 2
    assert activity.items_truncated is False
    assert activity.selected_series_ids == ("Read", "apply_patch")
    assert [(item.capability_id, item.uses) for item in activity.items] == [
        ("Read", 3),
        ("apply_patch", 1),
    ]
    read = activity.items[0]
    assert read.identity_count == 2
    assert read.top_identity is not None
    assert read.top_identity.id == f"person:{activity_env.user_id}"
    assert read.top_identity.uses == 2
    assert sum(point.uses for point in activity.series) == 4
    assert sum(point.uses for point in activity.aggregate_series) == 4
    assert sum(point.file_reads for point in activity.aggregate_series) == 0

    inventory_filters = RoutingActivityModelsFilters(
        start=start,
        end=start + timedelta(hours=2),
        source_protocols=SUPPORTED_ACTIVITY_SOURCE_PROTOCOLS,
    )
    first_page = await activity_env.service.tool_skill_inventory(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        filters=inventory_filters,
        mode="tools",
        query=RoutingToolSkillInventoryQuery(
            sort_by="name",
            sort_direction="asc",
            limit=1,
        ),
    )
    assert first_page.total_items == 2
    assert [item.capability_id for item in first_page.items] == ["apply_patch"]
    assert first_page.next_offset == 1

    searched = await activity_env.service.tool_skill_inventory(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        filters=inventory_filters,
        mode="tools",
        query=RoutingToolSkillInventoryQuery(search="read", limit=1),
    )
    assert searched.total_items == 1
    assert [item.capability_id for item in searched.items] == ["Read"]
    assert searched.next_offset is None

    responses_only = await activity_env.service.tool_skills(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        filters=RoutingActivityFilters(
            start=start,
            end=start + timedelta(hours=2),
            bucket_seconds=1800,
            source_protocols=("openai_responses",),
        ),
        mode="tools",
    )
    assert responses_only.total_uses == 2
    assert {item.capability_id for item in responses_only.items} == {
        "Read",
        "apply_patch",
    }

    selected = await activity_env.service.tool_skills(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        filters=filters,
        mode="tools",
        series_ids=("apply_patch",),
    )
    assert selected.selected_series_ids == ("apply_patch",)
    assert {(point.capability_id, point.uses) for point in selected.series} == {
        ("apply_patch", 1)
    }

    detail = await activity_env.service.tool_skill_detail(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        filters=filters,
        mode="tools",
        capability_id="Read",
    )
    assert detail is not None
    assert detail.item.uses == 3
    assert detail.versions == ()
    assert [(source.source, source.uses) for source in detail.sources] == [
        ("model_tool_call", 3)
    ]
    assert [(identity.id, identity.uses) for identity in detail.identities] == [
        (f"person:{activity_env.user_id}", 2),
        (f"key:{activity_env.shared_key_id}", 1),
    ]
    person = detail.identities[0]
    assert [(key.id, key.uses) for key in person.api_keys] == [
        (activity_env.assigned_key_id, 2)
    ]
    assert sum(point.uses for point in detail.series) == 3

    chat_only = await activity_env.service.tool_skills(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        filters=RoutingActivityFilters(
            start=start,
            end=start + timedelta(hours=2),
            bucket_seconds=1800,
            source_protocols=("openai_chat",),
        ),
        mode="tools",
    )
    assert chat_only.total_uses == 1
    assert [(item.capability_id, item.uses) for item in chat_only.items] == [
        ("Read", 1)
    ]

    anthropic_only = await activity_env.service.tool_skills(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        filters=RoutingActivityFilters(
            start=start,
            end=start + timedelta(hours=2),
            bucket_seconds=1800,
            source_protocols=("anthropic_messages",),
        ),
        mode="tools",
    )
    assert anthropic_only.total_uses == 1
    assert [(item.capability_id, item.uses) for item in anthropic_only.items] == [
        ("Read", 1)
    ]


@pytest.mark.asyncio
async def test_tool_inventory_searches_beyond_activity_item_cap(
    activity_env: ActivityEnv,
) -> None:
    start = datetime(2026, 7, 21, tzinfo=UTC)
    activity_env.session.add(
        make_request(
            activity_env,
            suffix="large-tool-inventory",
            received_at=start,
            api_key_id=activity_env.assigned_key_id,
            attributed_user_id=activity_env.user_id,
        )
    )
    await activity_env.session.flush()
    activity_env.session.add_all(
        [
            make_tool_skill_event(
                suffix=f"large-tool-{index}",
                request_suffix="large-tool-inventory",
                ordinal=index,
                event_type="tool_call",
                capability_id=f"inventory_tool_{index:04d}",
            )
            for index in range(1_005)
        ]
    )
    await activity_env.session.commit()

    page = await activity_env.service.tool_skill_inventory(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        filters=RoutingActivityModelsFilters(
            start=start,
            end=start + timedelta(hours=1),
            source_protocols=SUPPORTED_ACTIVITY_SOURCE_PROTOCOLS,
        ),
        mode="tools",
        query=RoutingToolSkillInventoryQuery(
            search="inventory_tool_1004",
            limit=20,
        ),
    )

    assert page.total_items == 1
    assert [item.capability_id for item in page.items] == ["inventory_tool_1004"]
    assert page.next_offset is None


@pytest.mark.asyncio
async def test_skill_activity_preserves_explicit_versions_and_evidence(
    activity_env: ActivityEnv,
) -> None:
    start = datetime(2026, 7, 20, tzinfo=UTC)
    activity_env.session.add_all(
        [
            make_request(
                activity_env,
                suffix="skill-v1",
                received_at=start + timedelta(minutes=5),
                source_protocol="openai_responses",
                api_key_id=activity_env.assigned_key_id,
                attributed_user_id=activity_env.user_id,
            ),
            make_request(
                activity_env,
                suffix="skill-v2",
                received_at=start + timedelta(minutes=35),
                source_protocol="anthropic_messages",
                api_key_id=activity_env.assigned_key_id,
                attributed_user_id=activity_env.user_id,
            ),
            make_request(
                activity_env,
                suffix="skill-chat",
                received_at=start + timedelta(minutes=50),
                source_protocol="openai_chat",
                api_key_id=activity_env.assigned_key_id,
                attributed_user_id=activity_env.user_id,
            ),
            make_request(
                activity_env,
                suffix="skill-read",
                received_at=start + timedelta(minutes=55),
                source_protocol="openai_chat",
                api_key_id=activity_env.assigned_key_id,
                attributed_user_id=activity_env.user_id,
            ),
            make_request(
                activity_env,
                suffix="skill-read-codex",
                received_at=start + timedelta(minutes=58),
                source_protocol="openai_responses",
                api_key_id=activity_env.assigned_key_id,
                attributed_user_id=activity_env.user_id,
            ),
        ]
    )
    await activity_env.session.flush()
    activity_env.session.add_all(
        [
            make_tool_skill_event(
                suffix="skill-v1",
                request_suffix="skill-v1",
                ordinal=0,
                event_type="skill_use",
                capability_id="codex:name:implementation-journal",
                observed_name="implementation-journal",
                skill_version="sha256:one",
                evidence_source="skill_content_injection",
            ),
            make_tool_skill_event(
                suffix="skill-v2",
                request_suffix="skill-v2",
                ordinal=0,
                event_type="skill_use",
                capability_id="claude:name:implementation-journal",
                observed_name="implementation-journal",
                skill_version="sha256:two",
                evidence_source="skill_tool_activation",
            ),
            make_tool_skill_event(
                suffix="skill-chat",
                request_suffix="skill-chat",
                ordinal=0,
                event_type="skill_use",
                capability_id="unattributed:name:implementation-journal",
                observed_name="implementation-journal",
                evidence_source="skill_command_expansion",
            ),
            make_tool_skill_event(
                suffix="skill-read",
                request_suffix="skill-read",
                ordinal=0,
                event_type="skill_load",
                capability_id="unattributed:name:implementation-journal",
                observed_name="implementation-journal",
                evidence_source="skill_file_read",
            ),
            make_tool_skill_event(
                suffix="skill-read-codex",
                request_suffix="skill-read-codex",
                ordinal=0,
                event_type="skill_load",
                capability_id="codex:name:implementation-journal",
                observed_name="implementation-journal",
                evidence_source="skill_file_read",
            ),
        ]
    )
    await activity_env.session.commit()

    filters = RoutingActivityFilters(
        start=start,
        end=start + timedelta(hours=1),
        bucket_seconds=1800,
        source_protocols=SUPPORTED_ACTIVITY_SOURCE_PROTOCOLS,
    )
    activity = await activity_env.service.tool_skills(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        filters=filters,
        mode="skills",
    )
    assert activity.total_uses == 3
    assert activity.total_file_reads == 2
    assert activity.total_items == 1
    assert activity.items[0].capability_id == "implementation-journal"
    assert activity.items[0].observed_name == "implementation-journal"
    assert activity.items[0].file_reads == 2
    assert activity.items[0].top_identity is not None
    assert activity.items[0].top_identity.uses == 3
    assert activity.items[0].top_identity.file_reads == 2
    assert [(point.uses, point.file_reads) for point in activity.series] == [
        (1, 0),
        (2, 2),
    ]

    detail = await activity_env.service.tool_skill_detail(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        filters=filters,
        mode="skills",
        capability_id="implementation-journal",
    )
    assert detail is not None
    assert detail.identities[0].uses == 3
    assert detail.identities[0].file_reads == 2
    assert {
        (version.version, version.uses, version.file_reads)
        for version in detail.versions
    } == {
        (None, 1, 2),
        ("sha256:one", 1, 0),
        ("sha256:two", 1, 0),
    }
    assert {
        (source.source, source.uses, source.file_reads) for source in detail.sources
    } == {
        ("skill_content_injection", 1, 0),
        ("skill_command_expansion", 1, 0),
        ("skill_tool_activation", 1, 0),
        ("skill_file_read", 0, 2),
    }
    assert {
        (
            origin.capability_id,
            origin.source_protocol,
            origin.evidence_source,
            origin.uses,
            origin.file_reads,
        )
        for origin in detail.origins
    } == {
        (
            "codex:name:implementation-journal",
            "openai_responses",
            "skill_content_injection",
            1,
            0,
        ),
        (
            "claude:name:implementation-journal",
            "anthropic_messages",
            "skill_tool_activation",
            1,
            0,
        ),
        (
            "unattributed:name:implementation-journal",
            "openai_chat",
            "skill_command_expansion",
            1,
            0,
        ),
        (
            "unattributed:name:implementation-journal",
            "openai_chat",
            "skill_file_read",
            0,
            1,
        ),
        (
            "codex:name:implementation-journal",
            "openai_responses",
            "skill_file_read",
            0,
            1,
        ),
    }

    responses_only_filters = RoutingActivityFilters(
        start=start,
        end=start + timedelta(hours=1),
        bucket_seconds=1800,
        source_protocols=("openai_responses",),
    )
    responses_only = await activity_env.service.tool_skills(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        filters=responses_only_filters,
        mode="skills",
    )
    assert responses_only.total_uses == 1
    assert responses_only.total_file_reads == 1
    assert [
        (item.capability_id, item.uses, item.file_reads)
        for item in responses_only.items
    ] == [
        ("implementation-journal", 1, 1)
    ]

    responses_detail = await activity_env.service.tool_skill_detail(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        filters=responses_only_filters,
        mode="skills",
        capability_id="implementation-journal",
    )
    assert responses_detail is not None
    assert {
        (version.version, version.uses, version.file_reads)
        for version in responses_detail.versions
    } == {
        (None, 0, 1),
        ("sha256:one", 1, 0),
    }
    assert {
        (source.source, source.uses, source.file_reads)
        for source in responses_detail.sources
    } == {
        ("skill_content_injection", 1, 0),
        ("skill_file_read", 0, 1),
    }
    assert [
        (
            origin.capability_id,
            origin.source_protocol,
            origin.evidence_source,
            origin.uses,
        )
        for origin in responses_detail.origins
    ] == [
        (
            "codex:name:implementation-journal",
            "openai_responses",
            "skill_content_injection",
            1,
        ),
        (
            "codex:name:implementation-journal",
            "openai_responses",
            "skill_file_read",
            0,
        )
    ]


@pytest.mark.asyncio
async def test_skill_series_defaults_follow_the_selected_metric(
    activity_env: ActivityEnv,
) -> None:
    start = datetime(2026, 7, 22, tzinfo=UTC)
    request_suffix = "skill-series-metric"
    activity_env.session.add(
        make_request(
            activity_env,
            suffix=request_suffix,
            received_at=start,
            api_key_id=activity_env.assigned_key_id,
            attributed_user_id=activity_env.user_id,
        )
    )
    await activity_env.session.flush()
    activity_env.session.add_all(
        [
            make_tool_skill_event(
                suffix=f"skill-use-{index}",
                request_suffix=request_suffix,
                ordinal=index,
                event_type="skill_use",
                capability_id=f"unattributed:name:frequent-skill-{index}",
                observed_name=f"frequent-skill-{index}",
                evidence_source="skill_command_expansion",
            )
            for index in range(6)
        ]
        + [
            make_tool_skill_event(
                suffix="skill-read-only",
                request_suffix=request_suffix,
                ordinal=6,
                event_type="skill_load",
                capability_id="unattributed:name:read-only-skill",
                observed_name="read-only-skill",
                evidence_source="skill_file_read",
            ),
            make_tool_skill_event(
                suffix="skill-read-only-again",
                request_suffix=request_suffix,
                ordinal=7,
                event_type="skill_load",
                capability_id="unattributed:name:read-only-skill",
                observed_name="read-only-skill",
                evidence_source="skill_file_read",
            ),
        ]
    )
    await activity_env.session.commit()

    filters = RoutingActivityFilters(
        start=start,
        end=start + timedelta(hours=1),
        bucket_seconds=900,
        source_protocols=SUPPORTED_ACTIVITY_SOURCE_PROTOCOLS,
    )
    uses_activity = await activity_env.service.tool_skills(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        filters=filters,
        mode="skills",
    )
    assert len(uses_activity.selected_series_ids) == 6
    assert "read-only-skill" not in uses_activity.selected_series_ids

    combined_activity = await activity_env.service.tool_skills(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        filters=filters,
        mode="skills",
        series_metric="activity",
    )
    assert combined_activity.items[0].capability_id == "read-only-skill"
    assert combined_activity.selected_series_ids[0] == "read-only-skill"
    assert len(combined_activity.selected_series_ids) == 7
    assert sum(point.file_reads for point in combined_activity.series) == 2
    assert sum(point.uses for point in combined_activity.aggregate_series) == 6
    assert sum(point.file_reads for point in combined_activity.aggregate_series) == 2

    reads_activity = await activity_env.service.tool_skills(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        filters=filters,
        mode="skills",
        series_metric="file_reads",
    )
    assert reads_activity.items[0].capability_id == "read-only-skill"
    assert reads_activity.selected_series_ids[0] == "read-only-skill"
    assert len(reads_activity.selected_series_ids) == 5
    assert sum(point.file_reads for point in reads_activity.series) == 2

    explicitly_selected = await activity_env.service.tool_skills(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        filters=filters,
        mode="skills",
        series_metric="file_reads",
        series_ids=("frequent-skill-5",),
    )
    assert explicitly_selected.selected_series_ids == ("frequent-skill-5",)
    assert sum(point.uses for point in explicitly_selected.aggregate_series) == 6
    assert sum(point.file_reads for point in explicitly_selected.aggregate_series) == 2

    inventory = await activity_env.service.tool_skill_inventory(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        filters=RoutingActivityModelsFilters(
            start=start,
            end=start + timedelta(hours=1),
            source_protocols=SUPPORTED_ACTIVITY_SOURCE_PROTOCOLS,
        ),
        mode="skills",
        query=RoutingToolSkillInventoryQuery(
            sort_by="file_reads",
            sort_direction="desc",
        ),
    )
    assert inventory.items[0].capability_id == "read-only-skill"


@pytest.mark.asyncio
async def test_skill_series_default_selection_caps_at_ten(
    activity_env: ActivityEnv,
) -> None:
    start = datetime(2026, 7, 22, tzinfo=UTC)
    request_suffix = "skill-series-cap"
    activity_env.session.add(
        make_request(
            activity_env,
            suffix=request_suffix,
            received_at=start,
            api_key_id=activity_env.assigned_key_id,
            attributed_user_id=activity_env.user_id,
        )
    )
    await activity_env.session.flush()
    activity_env.session.add_all(
        [
            make_tool_skill_event(
                suffix=f"skill-cap-{index}",
                request_suffix=request_suffix,
                ordinal=index,
                event_type="skill_use",
                capability_id=f"unattributed:name:skill-cap-{index}",
                observed_name=f"skill-cap-{index}",
                evidence_source="skill_command_expansion",
            )
            for index in range(12)
        ]
    )
    await activity_env.session.commit()

    activity = await activity_env.service.tool_skills(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        filters=RoutingActivityFilters(
            start=start,
            end=start + timedelta(hours=1),
            bucket_seconds=900,
            source_protocols=SUPPORTED_ACTIVITY_SOURCE_PROTOCOLS,
        ),
        mode="skills",
        series_metric="activity",
    )

    assert activity.total_uses == 12
    assert len(activity.selected_series_ids) == 10
    assert sum(point.uses for point in activity.series) == 10
