from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select

from agent_host.application import (
    OrganizationAccessError,
    OrganizationPermissionError,
    RoutingActivityFilters,
    RoutingActivityModelsFilters,
)
from agent_host.db import OrganizationMembership
from agent_host.domain import OrganizationRole

from routing_activity_test_support import (
    ActivityEnv,
    activity_env as activity_env,
    make_request,
    make_tool_skill_event,
)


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
                model="anthropic/claude-sonnet-4-6",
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
                model="anthropic/claude-sonnet-4-6",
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
        ),
    )

    assert activity.summary.model_steps == 9
    assert activity.summary.observed_conversations == 3
    assert activity.summary.switched_conversations == 2
    assert activity.summary.model_switches == 3
    assert activity.summary.cross_provider_switches == 3

    models = {(item.provider, item.model): item for item in activity.models}
    openai = models[("openai", "openai/gpt-4.1-mini")]
    assert openai.model_steps == 5
    assert openai.provider_total_tokens == 500
    assert Decimal(openai.provider_spend_usd or "0") == Decimal("0.005")
    assert openai.provider_latency_p95_ms == 400
    assert openai.non_completed_steps == 1
    anthropic = models[("anthropic", "anthropic/claude-sonnet-4-6")]
    assert anthropic.model_steps == 2
    assert anthropic.provider_latency_p95_ms == 325
    assert models[(None, "selector-unresolved")].non_completed_steps == 1

    transitions = {
        (item.from_model, item.to_model): item for item in activity.transitions
    }
    upshift = transitions[("openai/gpt-4.1-mini", "anthropic/claude-sonnet-4-6")]
    assert upshift.occurrences == 2
    assert upshift.conversations == 2
    assert upshift.tool_continuations == 1
    assert (
        transitions[("anthropic/claude-sonnet-4-6", "openai/gpt-4.1-mini")].occurrences
        == 1
    )

    anthropic_only = await activity_env.service.models(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        filters=RoutingActivityModelsFilters(
            start=start,
            end=start + timedelta(hours=1),
            models=("anthropic/claude-sonnet-4-6",),
        ),
    )
    assert anthropic_only.summary.model_steps == 2
    assert anthropic_only.summary.model_switches == 2
    assert anthropic_only.summary.switched_conversations == 2
    assert len(anthropic_only.transitions) == 1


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
                model="anthropic/claude-sonnet-4-6",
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
                model="anthropic/claude-sonnet-4-6",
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
        ),
    )

    assert activity.summary.observed_conversations == 2
    assert activity.summary.switched_conversations == 0
    assert activity.summary.model_switches == 0
    assert activity.summary.cross_provider_switches == 0
    assert activity.transitions == ()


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
            api_key_id=activity_env.shared_key_id,
        ),
        make_request(
            activity_env,
            suffix="tool-other-org",
            received_at=start + timedelta(minutes=70),
            organization_id=activity_env.other_organization_id,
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
        ]
    )
    await activity_env.session.commit()

    chat_options = await activity_env.service.filter_options(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        start=start,
        end=start + timedelta(hours=2),
    )
    assert "anthropic/claude-opus-4-6" not in {item.id for item in chat_options.models}

    all_protocol_options = await activity_env.service.filter_options(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        start=start,
        end=start + timedelta(hours=2),
        source_scope="all",
    )
    assert "anthropic/claude-opus-4-6" in {
        item.id for item in all_protocol_options.models
    }
    assert "anthropic" in all_protocol_options.providers

    filters = RoutingActivityFilters(
        start=start,
        end=start + timedelta(hours=2),
        bucket_seconds=1800,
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
                capability_id="implementation-journal",
                observed_name="Implementation Journal",
                skill_version="sha256:one",
                evidence_source="codex_explicit_injection",
            ),
            make_tool_skill_event(
                suffix="skill-v2",
                request_suffix="skill-v2",
                ordinal=0,
                event_type="skill_use",
                capability_id="implementation-journal",
                observed_name="Implementation Journal",
                skill_version="sha256:two",
                evidence_source="anthropic_skill_activation",
            ),
        ]
    )
    await activity_env.session.commit()

    filters = RoutingActivityFilters(
        start=start,
        end=start + timedelta(hours=1),
        bucket_seconds=1800,
    )
    activity = await activity_env.service.tool_skills(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        filters=filters,
        mode="skills",
    )
    assert activity.total_uses == 2
    assert activity.total_items == 1
    assert activity.items[0].observed_name == "Implementation Journal"

    detail = await activity_env.service.tool_skill_detail(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        filters=filters,
        mode="skills",
        capability_id="implementation-journal",
    )
    assert detail is not None
    assert {(version.version, version.uses) for version in detail.versions} == {
        ("sha256:one", 1),
        ("sha256:two", 1),
    }
    assert {(source.source, source.uses) for source in detail.sources} == {
        ("codex_explicit_injection", 1),
        ("anthropic_skill_activation", 1),
    }
