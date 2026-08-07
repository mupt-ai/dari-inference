"""Cross-protocol People and Models Activity behavior."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from agent_host.contracts import RoutingSourceProtocol
from agent_host.application import (
    SUPPORTED_ACTIVITY_SOURCE_PROTOCOLS,
    RoutingActivityFilters,
    RoutingActivityModelsFilters,
)
from routing_activity_test_support import (
    ActivityEnv,
    activity_env as activity_env,
    make_request,
)


@pytest.mark.asyncio
async def test_people_keys_keeps_same_conversation_id_separate_by_protocol(
    activity_env: ActivityEnv,
) -> None:
    start = datetime(2026, 7, 14, tzinfo=UTC)
    common = {
        "api_key_id": activity_env.assigned_key_id,
        "attributed_user_id": activity_env.user_id,
        "conversation_id": "shared-protocol-conversation",
        "total_tokens": 100,
        "cost": "0.001",
    }
    activity_env.session.add_all(
        [
            make_request(
                activity_env,
                suffix="person-chat-protocol",
                received_at=start,
                source_protocol="openai_chat",
                **common,
            ),
            make_request(
                activity_env,
                suffix="person-responses-protocol",
                received_at=start + timedelta(seconds=1),
                source_protocol="openai_responses",
                **common,
            ),
            make_request(
                activity_env,
                suffix="person-messages-protocol",
                received_at=start + timedelta(seconds=2),
                source_protocol="anthropic_messages",
                model="anthropic/claude-sonnet-4-6",
                provider="anthropic",
                **common,
            ),
        ]
    )
    await activity_env.session.commit()

    people = await activity_env.service.people_keys(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        filters=RoutingActivityModelsFilters(
            start=start,
            end=start + timedelta(minutes=1),
            source_protocols=SUPPORTED_ACTIVITY_SOURCE_PROTOCOLS,
        ),
    )
    person = next(
        identity
        for identity in people.identities
        if identity.user_id == activity_env.user_id
    )
    assert person.conversations == 3
    assert person.messages_sent == 3
    assert person.model_steps == 3
    assert {
        (item.provider, item.model): item.model_steps for item in person.model_mix
    } == {
        ("openai", "openai/gpt-4.1-mini"): 2,
        ("anthropic", "anthropic/claude-sonnet-4-6"): 1,
    }

    series = await activity_env.service.people_series(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        filters=RoutingActivityFilters(
            start=start,
            end=start + timedelta(minutes=1),
            bucket_seconds=60,
            source_protocols=SUPPORTED_ACTIVITY_SOURCE_PROTOCOLS,
        ),
        comparison_user_ids=(activity_env.user_id,),
    )
    assert len(series.people_series) == 1
    assert series.people_series[0].conversations == 3

    responses_only = await activity_env.service.people_keys(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        filters=RoutingActivityModelsFilters(
            start=start,
            end=start + timedelta(minutes=1),
            source_protocols=("openai_responses",),
        ),
    )
    assert responses_only.identities[0].conversations == 1
    assert responses_only.identities[0].model_steps == 1


@pytest.mark.asyncio
async def test_people_keys_multi_protocol_preserves_zdr_and_key_attribution(
    activity_env: ActivityEnv,
) -> None:
    start = datetime(2026, 7, 14, tzinfo=UTC)
    requests = []
    for protocol_index, source_protocol in enumerate(
        SUPPORTED_ACTIVITY_SOURCE_PROTOCOLS
    ):
        for zdr_index, zdr in enumerate((False, True)):
            received_at = start + timedelta(
                seconds=(protocol_index * 4) + (zdr_index * 2)
            )
            requests.extend(
                [
                    make_request(
                        activity_env,
                        suffix=f"zdr-assigned-{protocol_index}-{zdr_index}",
                        received_at=received_at,
                        source_protocol=source_protocol,
                        api_key_id=activity_env.assigned_key_id,
                        attributed_user_id=activity_env.user_id,
                        conversation_id=(f"zdr-assigned-{source_protocol}-{zdr_index}"),
                        total_tokens=100,
                        cost="0.001",
                        zdr=zdr,
                    ),
                    make_request(
                        activity_env,
                        suffix=f"zdr-shared-{protocol_index}-{zdr_index}",
                        received_at=received_at + timedelta(seconds=1),
                        source_protocol=source_protocol,
                        api_key_id=activity_env.shared_key_id,
                        conversation_id=f"zdr-shared-{source_protocol}-{zdr_index}",
                        total_tokens=200,
                        cost="0.002",
                        zdr=zdr,
                    ),
                ]
            )
    activity_env.session.add_all(requests)
    await activity_env.session.commit()

    async def scoped(source_protocols: tuple[RoutingSourceProtocol, ...]):
        return await activity_env.service.people_keys(
            activity_env.session,
            activity_env.organization_id,
            user_id=activity_env.user_id,
            filters=RoutingActivityModelsFilters(
                start=start,
                end=start + timedelta(minutes=1),
                source_protocols=source_protocols,
            ),
        )

    all_activity = await scoped(SUPPORTED_ACTIVITY_SOURCE_PROTOCOLS)
    identities = {identity.id: identity for identity in all_activity.identities}
    person = identities[f"person:{activity_env.user_id}"]
    shared = identities[f"key:{activity_env.shared_key_id}"]
    assert (person.messages_sent, person.model_steps, person.conversations) == (6, 6, 6)
    assert person.provider_total_tokens == 600
    assert Decimal(person.provider_spend_usd or "0") == Decimal("0.006")
    assert (shared.messages_sent, shared.model_steps, shared.conversations) == (6, 6, 6)
    assert shared.provider_total_tokens == 1_200
    assert Decimal(shared.provider_spend_usd or "0") == Decimal("0.012")

    series = await activity_env.service.people_series(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        filters=RoutingActivityFilters(
            start=start,
            end=start + timedelta(minutes=1),
            bucket_seconds=60,
            source_protocols=SUPPORTED_ACTIVITY_SOURCE_PROTOCOLS,
        ),
        comparison_user_ids=(activity_env.user_id,),
    )
    assert len(series.people_series) == 1
    assert series.people_series[0].messages_sent == 6
    assert series.people_series[0].conversations == 6

    for source_protocol in SUPPORTED_ACTIVITY_SOURCE_PROTOCOLS:
        protocol_activity = await scoped((source_protocol,))
        protocol_identities = {
            identity.id: identity for identity in protocol_activity.identities
        }
        assert protocol_identities[f"person:{activity_env.user_id}"].messages_sent == 2
        assert (
            protocol_identities[f"key:{activity_env.shared_key_id}"].messages_sent == 2
        )


@pytest.mark.asyncio
async def test_models_separate_conversations_and_transitions_by_source_protocol(
    activity_env: ActivityEnv,
) -> None:
    start = datetime(2026, 7, 14, tzinfo=UTC)
    common = {
        "api_key_id": activity_env.assigned_key_id,
        "attributed_user_id": activity_env.user_id,
        "conversation_id": "shared-protocol-conversation",
        "cost": "0.001",
        "total_tokens": 100,
    }
    activity_env.session.add_all(
        [
            make_request(
                activity_env,
                suffix="models-chat-first",
                received_at=start,
                source_protocol="openai_chat",
                **common,
            ),
            make_request(
                activity_env,
                suffix="models-responses-first",
                received_at=start + timedelta(seconds=1),
                source_protocol="openai_responses",
                **common,
            ),
            make_request(
                activity_env,
                suffix="models-messages-only",
                received_at=start + timedelta(seconds=2),
                source_protocol="anthropic_messages",
                **common,
            ),
            make_request(
                activity_env,
                suffix="models-chat-second",
                received_at=start + timedelta(seconds=3),
                source_protocol="openai_chat",
                model="anthropic/claude-sonnet-4-6",
                provider="anthropic",
                **common,
            ),
            make_request(
                activity_env,
                suffix="models-responses-second",
                received_at=start + timedelta(seconds=4),
                source_protocol="openai_responses",
                request_kind="tool_continuation",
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
            end=start + timedelta(minutes=1),
            source_protocols=SUPPORTED_ACTIVITY_SOURCE_PROTOCOLS,
        ),
    )

    assert activity.summary.model_steps == 5
    assert activity.summary.observed_conversations == 3
    assert activity.summary.switched_conversations == 2
    assert activity.summary.model_switches == 2
    assert activity.summary.cross_provider_switches == 2
    assert len(activity.transitions) == 1
    transition = activity.transitions[0]
    assert transition.from_model == "openai/gpt-4.1-mini"
    assert transition.to_model == "anthropic/claude-sonnet-4-6"
    assert transition.occurrences == 2
    assert transition.conversations == 2
    assert transition.tool_continuations == 1

    expected_by_protocol = {
        "openai_chat": (2, 1, 1),
        "openai_responses": (2, 1, 1),
        "anthropic_messages": (1, 1, 0),
    }
    for source_protocol, expected in expected_by_protocol.items():
        scoped = await activity_env.service.models(
            activity_env.session,
            activity_env.organization_id,
            user_id=activity_env.user_id,
            filters=RoutingActivityModelsFilters(
                start=start,
                end=start + timedelta(minutes=1),
                source_protocols=(source_protocol,),
            ),
        )
        expected_steps, expected_conversations, expected_switches = expected
        assert scoped.summary.model_steps == expected_steps
        assert scoped.summary.observed_conversations == expected_conversations
        assert scoped.summary.model_switches == expected_switches
        assert scoped.summary.switched_conversations == expected_switches
        assert scoped.summary.cross_provider_switches == expected_switches
        if expected_switches:
            assert len(scoped.transitions) == 1
            assert scoped.transitions[0].occurrences == 1
            assert scoped.transitions[0].conversations == 1
        else:
            assert scoped.transitions == ()
