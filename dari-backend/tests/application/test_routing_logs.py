from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from pydantic import ValidationError
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.application import OrganizationService, RoutingRequestLogService
from agent_host.contracts import (
    BootstrapUserRequest,
    CreateOrganizationApiKeyRequest,
    RoutingRequestIngestPayload,
    RoutingToolResultObservationIngest,
    RoutingToolSkillEventIngest,
)
from agent_host.db import (
    CostEvent,
    ModelRouter,
    OrganizationApiKey,
    RoutingPrefixEntry,
    RoutingRequest,
    RoutingSessionPin,
    RoutingToolResultObservation,
    RoutingToolSkillEvent,
)

from routing_logs_test_support import (
    BLOB_KINDS,
    BUCKET,
    IR_REQUEST_METADATA,
    PREFIX_HASH,
    TOUCHED_HASH,
    LogEnv,
    UnexpectedInvitationEmailSender,
    env_payload,
    log_env as log_env,
    routing_log_payload,
)

HARNESS_CONVERSATION_ID = f"hconv_{'a' * 58}"


async def test_record_request_writes_row_blobs_and_prefix_entry(
    log_env: LogEnv,
) -> None:
    result = await log_env.service.record_request(log_env.session, env_payload(log_env))
    assert result.created is True

    row = (await log_env.session.execute(select(RoutingRequest))).scalar_one()
    assert row.id == result.id
    assert row.status == "completed"
    assert row.zdr is False
    assert row.legacy_routing_instructions_present is False
    assert row.client_request_id is None
    assert row.source_protocol is None
    assert row.request_kind is None
    assert row.conversation_id == "c-123"
    assert row.blob_bucket == BUCKET
    assert row.request_blob_format == "chat_projection_v1"
    assert row.api_key_id == log_env.api_key_id
    assert row.attributed_user_id == log_env.user_id
    assert row.selector_model == "openai/gpt-5.4-nano"
    assert row.selector_evals == [{"id": "evl_1", "name": "Benchmark"}]
    assert row.selector_previous_model == "anthropic/claude-fable-5"
    assert row.selector_pricing_known is True
    assert row.selector_cache_read_tokens == 2000

    assert row.provider_stop_reason == "stop"
    assert row.decision_details == {
        "type": "dari",
        "note": "test",
        "selected_reasoning_effort": "high",
    }
    # Truncated to 2000 chars (secret scrubbing happens reporter-side).
    assert row.error_message is not None
    assert len(row.error_message) == 2000
    assert row.provider_cache_read_tokens == 2000
    assert row.provider_total_cost_usd == Decimal("0.003105")
    assert row.provider_pricing_known is True
    assert row.benchmark_replay_cost_usd == Decimal("0.003105")
    assert row.benchmark_replay_raw_cost_usd == Decimal("0.004")
    assert row.benchmark_model_id == "anthropic/claude-fable-5"
    assert row.benchmark_estimator_version == "sticky-cache-v2"
    assert row.benchmark_input_rate_usd_per_mtok == Decimal("10")
    assert row.benchmark_cached_input_rate_usd_per_mtok == Decimal("1")
    assert row.benchmark_cache_write_rate_usd_per_mtok == Decimal("12.5")
    assert row.benchmark_output_rate_usd_per_mtok == Decimal("50")

    blob_keys = {
        "client_request": row.request_blob_key,
        "client_response": row.response_blob_key,
        "selector_prompt": row.selector_prompt_blob_key,
        "selector_output": row.selector_output_blob_key,
    }
    for kind, key in blob_keys.items():
        assert key == f"routing/{log_env.organization_id}/{result.id}/{kind}.json"
        stored = await log_env.object_store.get_object_metadata(
            bucket=BUCKET, object_key=key
        )
        assert stored is not None

    entry = (await log_env.session.execute(select(RoutingPrefixEntry))).scalar_one()
    assert entry.prefix_hash == PREFIX_HASH
    assert entry.router_id == log_env.router_id
    assert entry.prompt_tokens == 2510
    assert entry.benchmark_replay_depth == 2510
    assert entry.provider_block_depth == 5
    assert entry.prompt_anchor_depth == 3
    assert entry.pending_lease_decided_at_depth == 3
    assert entry.reasoning_bucket == "high"


async def test_harness_conversation_id_round_trips_through_prefix_resolution(
    log_env: LogEnv,
) -> None:
    payload = env_payload(log_env)
    assert payload.prefix_entry is not None
    payload = payload.model_copy(
        update={
            "conversation_id": HARNESS_CONVERSATION_ID,
            "prefix_entry": payload.prefix_entry.model_copy(
                update={"conversation_id": HARNESS_CONVERSATION_ID}
            ),
        }
    )

    result = await log_env.service.record_request(log_env.session, payload)
    request = await log_env.session.get(RoutingRequest, result.id)
    assert request is not None
    assert request.conversation_id == HARNESS_CONVERSATION_ID

    resolved = await log_env.router_service.resolve_router_for_organization(
        log_env.session,
        router_id=log_env.router_id,
        organization_id=log_env.organization_id,
        prefix_hashes=[PREFIX_HASH],
    )
    assert resolved is not None
    assert len(resolved.prefix_hits) == 1
    assert resolved.prefix_hits[0].conversation_id == HARNESS_CONVERSATION_ID


async def test_record_request_persists_client_correlation_and_activity_shape(
    log_env: LogEnv,
) -> None:
    result = await log_env.service.record_request(
        log_env.session,
        env_payload(
            log_env,
            request_id="dari-attempt-id",
            client_request_id="caller-correlation-id",
            source_protocol="openai_chat",
            request_kind="tool_continuation",
        ),
    )

    request = await log_env.session.get(RoutingRequest, result.id)
    assert request is not None
    assert request.request_id == "dari-attempt-id"
    assert request.client_request_id == "caller-correlation-id"
    assert request.source_protocol == "openai_chat"
    assert request.request_kind == "tool_continuation"


async def test_record_request_persists_structured_tool_and_skill_events(
    log_env: LogEnv,
) -> None:
    result = await log_env.service.record_request(
        log_env.session,
        env_payload(
            log_env,
            tool_skill_events=[
                RoutingToolSkillEventIngest(
                    event_type="tool_call",
                    tool_call_id="call_read_file_1",
                    exchange_context_hash="c" * 64,
                    capability_id="mcp__repo__read_file",
                    observed_name="mcp__repo__read_file",
                    evidence_source="model_tool_call",
                    ordinal=1,
                ),
                RoutingToolSkillEventIngest(
                    event_type="skill_use",
                    capability_id="implementation-journal",
                    observed_name="Implementation Journal",
                    skill_version="2.1.0",
                    evidence_source="skill_content_injection",
                    ordinal=2,
                ),
                RoutingToolSkillEventIngest(
                    event_type="skill_load",
                    tool_call_id="call_read_skill_1",
                    exchange_context_hash="d" * 64,
                    capability_id="unattributed:name:implementation-journal",
                    observed_name="implementation-journal",
                    evidence_source="skill_file_read",
                    ordinal=3,
                ),
            ],
        ),
    )

    events = (
        (
            await log_env.session.execute(
                select(RoutingToolSkillEvent).order_by(RoutingToolSkillEvent.ordinal)
            )
        )
        .scalars()
        .all()
    )
    assert [event.routing_request_id for event in events] == [result.id] * 3
    assert [event.event_type for event in events] == [
        "tool_call",
        "skill_use",
        "skill_load",
    ]
    assert [event.capability_id for event in events] == [
        "mcp__repo__read_file",
        "implementation-journal",
        "unattributed:name:implementation-journal",
    ]
    assert [event.tool_call_id for event in events] == [
        "call_read_file_1",
        None,
        "call_read_skill_1",
    ]
    assert [event.exchange_context_hash for event in events] == [
        "c" * 64,
        None,
        "d" * 64,
    ]
    assert events[1].skill_version == "2.1.0"


@pytest.mark.parametrize(
    ("event_type", "evidence_source"),
    [
        ("skill_load", "skill_command_expansion"),
        ("skill_use", "skill_file_read"),
        ("tool_call", "skill_file_read"),
    ],
)
def test_tool_skill_event_requires_file_read_pairing(
    event_type: str,
    evidence_source: str,
) -> None:
    with pytest.raises(ValidationError, match="must be paired"):
        RoutingToolSkillEventIngest(
            event_type=event_type,
            capability_id="unattributed:name:openai-docs",
            observed_name="openai-docs",
            evidence_source=evidence_source,
            ordinal=0,
        )


async def test_record_request_accepts_legacy_tool_event_without_call_id(
    log_env: LogEnv,
) -> None:
    result = await log_env.service.record_request(
        log_env.session,
        env_payload(
            log_env,
            tool_skill_events=[
                RoutingToolSkillEventIngest(
                    event_type="tool_call",
                    capability_id="legacy_tool",
                    observed_name="legacy_tool",
                    evidence_source="model_tool_call",
                    ordinal=0,
                )
            ],
        ),
    )

    event = (await log_env.session.execute(select(RoutingToolSkillEvent))).scalar_one()
    assert event.routing_request_id == result.id
    assert event.tool_call_id is None


async def test_record_request_rejects_api_key_from_another_organization(
    log_env: LogEnv,
) -> None:
    organization_service = OrganizationService(
        invitation_email_sender=UnexpectedInvitationEmailSender(),
    )
    other = await organization_service.bootstrap_user(
        log_env.session,
        BootstrapUserRequest(
            supabase_user_id="sup_other_routing_logs",
            email="other-routing-logs@example.test",
            display_name="Other Routing Logs",
        ),
    )
    other_key = await organization_service.create_api_key(
        log_env.session,
        other.organizations[0].id,
        CreateOrganizationApiKeyRequest(label="Other Routing", key_type="routing"),
        user_id=other.user_id,
    )

    with pytest.raises(ValueError, match="API key does not exist or does not belong"):
        await log_env.service.record_request(
            log_env.session,
            env_payload(log_env).model_copy(
                update={"api_key_id": other_key.metadata.id}
            ),
        )


async def test_record_request_keeps_request_time_attribution(
    log_env: LogEnv,
) -> None:
    result = await log_env.service.record_request(
        log_env.session,
        env_payload(log_env, request_id="chatcmpl-attribution-snapshot"),
    )
    api_key = await log_env.session.get(OrganizationApiKey, log_env.api_key_id)
    assert api_key is not None
    api_key.attributed_to_user_id = None
    await log_env.session.commit()

    request = await log_env.session.get(RoutingRequest, result.id)
    assert request is not None
    assert request.api_key_id == log_env.api_key_id
    assert request.attributed_user_id == log_env.user_id


async def test_record_request_zdr_skips_blobs_but_keeps_row(log_env: LogEnv) -> None:
    result = await log_env.service.record_request(
        log_env.session,
        env_payload(
            log_env,
            zdr=True,
            tool_skill_events=[
                RoutingToolSkillEventIngest(
                    event_type="tool_call",
                    tool_call_id="call_send_email_1",
                    capability_id="send_customer_email",
                    observed_name="send_customer_email",
                    evidence_source="model_tool_call",
                    ordinal=0,
                )
            ],
            tool_result_observations=[
                RoutingToolResultObservationIngest(
                    tool_call_id="call_send_email_0",
                    exchange_context_hash="c" * 64,
                    ordinal=1,
                )
            ],
        ),
    )
    assert result.created is True

    row = (await log_env.session.execute(select(RoutingRequest))).scalar_one()
    assert row.zdr is True
    assert row.blob_bucket is None
    assert row.request_blob_key is None
    assert row.request_blob_format is None
    assert row.response_blob_key is None
    assert row.selector_prompt_blob_key is None
    assert row.selector_output_blob_key is None
    # Metadata, tokens, and costs are still recorded; reasons are not,
    # because selector reasons paraphrase user content.
    assert row.selector_input_tokens == 10
    assert row.provider_total_cost_usd == Decimal("0.003105")
    assert row.selector_reason is None
    assert row.error_message is None
    assert row.request_metadata == IR_REQUEST_METADATA
    assert (
        await log_env.session.execute(select(RoutingToolSkillEvent))
    ).scalar_one_or_none() is None
    assert (
        await log_env.session.execute(select(RoutingToolResultObservation))
    ).scalar_one_or_none() is None

    for kind in BLOB_KINDS:
        stored = await log_env.object_store.get_object_metadata(
            bucket=BUCKET,
            object_key=f"routing/{log_env.organization_id}/{result.id}/{kind}.json",
        )
        assert stored is None

    entry = (await log_env.session.execute(select(RoutingPrefixEntry))).scalar_one()
    assert entry.prefix_hash == PREFIX_HASH


async def test_record_request_replaces_oversized_json_with_sentinel(
    log_env: LogEnv,
) -> None:
    oversized = env_payload(log_env).model_copy(
        update={
            "decision_details": {"blob": "x" * (70 * 1024)},
            "request_metadata": {"blob": "x" * (70 * 1024)},
        }
    )
    result = await log_env.service.record_request(log_env.session, oversized)
    row = (await log_env.session.execute(select(RoutingRequest))).scalar_one()
    assert result.created is True
    assert row.decision_details is not None
    assert row.decision_details["_truncated"] is True
    assert row.decision_details["size_bytes"] > 64 * 1024
    assert row.request_metadata is not None
    assert row.request_metadata["_truncated"] is True
    assert row.request_metadata["size_bytes"] > 64 * 1024
    # Bounded columns never reject the row.
    assert row.status == "completed"


async def test_record_request_is_idempotent_on_request_id(log_env: LogEnv) -> None:
    payload = env_payload(
        log_env,
        tool_skill_events=[
            RoutingToolSkillEventIngest(
                event_type="skill_use",
                capability_id="codex:name:openai-docs",
                observed_name="openai-docs",
                evidence_source="skill_content_injection",
                ordinal=2,
            ),
            RoutingToolSkillEventIngest(
                event_type="skill_use",
                capability_id="unattributed:name:openai-docs",
                observed_name="openai-docs",
                evidence_source="skill_command_expansion",
                ordinal=3,
            ),
            RoutingToolSkillEventIngest(
                event_type="skill_use",
                tool_call_id="call_retry_skill_1",
                capability_id="claude:name:openai-docs",
                observed_name="openai-docs",
                evidence_source="skill_tool_activation",
                ordinal=4,
            ),
        ],
        tool_result_observations=[
            RoutingToolResultObservationIngest(
                tool_call_id="call_prior_1",
                exchange_context_hash="b" * 64,
                ordinal=1,
            )
        ],
    )
    first = await log_env.service.record_request(log_env.session, payload)
    replay = await log_env.service.record_request(log_env.session, payload)
    assert replay.id == first.id
    assert replay.created is False
    requests = (await log_env.session.execute(select(RoutingRequest))).scalars().all()
    assert len(requests) == 1
    events = (
        (await log_env.session.execute(select(RoutingToolSkillEvent))).scalars().all()
    )
    observations = (
        (await log_env.session.execute(select(RoutingToolResultObservation)))
        .scalars()
        .all()
    )
    assert len(events) == 3
    assert len(observations) == 1


async def test_distinct_requests_store_distinct_skill_invocations(
    log_env: LogEnv,
) -> None:
    event = RoutingToolSkillEventIngest(
        event_type="skill_use",
        capability_id="unattributed:name:openai-docs",
        observed_name="openai-docs",
        evidence_source="skill_command_expansion",
        ordinal=0,
    )
    first = await log_env.service.record_request(
        log_env.session,
        env_payload(
            log_env, request_id="skill-invocation-a", tool_skill_events=[event]
        ),
    )
    second = await log_env.service.record_request(
        log_env.session,
        env_payload(
            log_env, request_id="skill-invocation-b", tool_skill_events=[event]
        ),
    )

    assert first.id != second.id
    events = (
        (await log_env.session.execute(select(RoutingToolSkillEvent))).scalars().all()
    )
    assert len(events) == 2


async def test_record_request_honors_current_router_zdr_over_snapshot(
    log_env: LogEnv,
) -> None:
    # A report carrying zdr=False for a router that toggled ZDR on after the
    # request resolved must still be persisted content-free.
    router = await log_env.session.get(ModelRouter, log_env.router_id)
    assert router is not None
    router.zdr = True
    await log_env.session.commit()

    result = await log_env.service.record_request(
        log_env.session,
        env_payload(
            log_env,
            tool_skill_events=[
                RoutingToolSkillEventIngest(
                    event_type="tool_call",
                    tool_call_id="call_router_zdr_1",
                    exchange_context_hash="c" * 64,
                    capability_id="write_file",
                    observed_name="write_file",
                    evidence_source="model_tool_call",
                    ordinal=2,
                )
            ],
            tool_result_observations=[
                RoutingToolResultObservationIngest(
                    tool_call_id="call_prior_router_zdr_1",
                    exchange_context_hash="b" * 64,
                    ordinal=1,
                )
            ],
        ),
    )
    assert result.created is True

    row = (await log_env.session.execute(select(RoutingRequest))).scalar_one()
    assert row.zdr is True
    assert row.blob_bucket is None
    assert row.request_blob_key is None
    assert row.request_blob_format is None
    assert row.error_message is None
    assert row.selector_reason is None
    assert (
        await log_env.session.execute(select(RoutingToolSkillEvent))
    ).scalar_one_or_none() is None
    assert (
        await log_env.session.execute(select(RoutingToolResultObservation))
    ).scalar_one_or_none() is None
    for kind in BLOB_KINDS:
        stored = await log_env.object_store.get_object_metadata(
            bucket=BUCKET,
            object_key=f"routing/{log_env.organization_id}/{result.id}/{kind}.json",
        )
        assert stored is None


async def test_record_request_merge_never_backdates_prefix_entry(
    log_env: LogEnv,
) -> None:
    # The identical turn served twice (client retry) produces the same entry
    # hash; a delayed ingest of the earlier request must not backdate the
    # entry or overwrite it with stale data. Force the cleanup path too: SQLite
    # reloads timezone-aware columns as naive datetimes, so ORM DML must not use
    # Python-side evaluation for timestamp predicates.
    service = RoutingRequestLogService(
        object_store=log_env.object_store, bucket=BUCKET, cleanup_probability=1.0
    )
    await service.record_request(
        log_env.session, env_payload(log_env, request_id="chatcmpl-retry-late")
    )
    fresh = (await log_env.session.execute(select(RoutingPrefixEntry))).scalar_one()
    fresh_updated_at = fresh.updated_at

    stale_payload = env_payload(log_env, request_id="chatcmpl-retry-early")
    stale_payload = stale_payload.model_copy(
        update={"received_at": datetime.now(tz=UTC) - timedelta(minutes=3)}
    )
    stale_entry = stale_payload.prefix_entry
    assert stale_entry is not None
    stale_payload = stale_payload.model_copy(
        update={"prefix_entry": stale_entry.model_copy(update={"prompt_tokens": 1})}
    )
    await service.record_request(log_env.session, stale_payload)

    entry = (await log_env.session.execute(select(RoutingPrefixEntry))).scalar_one()
    assert entry.updated_at == fresh_updated_at
    assert entry.prompt_tokens == 2510


def test_ingest_payload_requires_aware_received_at() -> None:
    # A naive received_at would silently skew the 5-minute prefix freshness
    # window, so the contract rejects it outright.
    payload = routing_log_payload(organization_id="org_x", router_id="rtr_x")
    data = payload.model_dump()
    data["received_at"] = datetime(2026, 6, 10, 12, 0, 0)  # noqa: DTZ001 - naive on purpose
    with pytest.raises(ValidationError):
        RoutingRequestIngestPayload.model_validate(data)


def test_ingest_payload_ignores_fields_from_older_routing_revisions() -> None:
    data = routing_log_payload(organization_id="org_x", router_id="rtr_x").model_dump()
    data["instructions_present"] = True

    parsed = RoutingRequestIngestPayload.model_validate(data)

    assert "instructions_present" not in parsed.model_dump()


async def test_record_request_concurrent_loser_deletes_its_blobs(
    log_env: LogEnv,
) -> None:
    service = log_env.service
    winner = await service.record_request(log_env.session, env_payload(log_env))

    # Simulate the race: the duplicate pre-check misses because the winner had
    # not committed yet, so the loser writes blobs and only collides at commit
    # time on the unique request_id.
    real_lookup = service._existing_request_id
    lookups = {"count": 0}

    async def racy_lookup(session: AsyncSession, request_id: str) -> str | None:
        lookups["count"] += 1
        if lookups["count"] == 1:
            return None
        return await real_lookup(session, request_id)

    service._existing_request_id = racy_lookup  # type: ignore[method-assign]

    delete_attempts: list[str] = []
    real_delete = log_env.object_store.delete_object

    async def flaky_delete(*, bucket: str, object_key: str) -> None:
        delete_attempts.append(object_key)
        # The first deletion failing must not fail the ingest.
        if len(delete_attempts) == 1:
            raise RuntimeError("object store hiccup")
        await real_delete(bucket=bucket, object_key=object_key)

    log_env.object_store.delete_object = flaky_delete  # type: ignore[method-assign]

    # The loser carries no response body, so its response blob key is None and
    # the cleanup loop must skip it.
    loser_payload = env_payload(log_env).model_copy(
        update={"client_response_json": None}
    )
    loser = await service.record_request(log_env.session, loser_payload)

    assert loser.created is False
    assert loser.id == winner.id
    requests = (await log_env.session.execute(select(RoutingRequest))).scalars().all()
    assert len(requests) == 1
    # The loser's three written blobs (no response) were under its own
    # (discarded) request pk; all are attempted even though one delete failed.
    assert len(delete_attempts) == 3
    for object_key in delete_attempts:
        assert winner.id not in object_key


async def test_record_request_reraises_non_duplicate_integrity_errors(
    log_env: LogEnv,
) -> None:
    from sqlalchemy.exc import IntegrityError

    service = log_env.service
    await service.record_request(log_env.session, env_payload(log_env))

    # With the idempotency lookup blinded, the duplicate insert raises and no
    # winning row is found afterwards — the error must propagate.
    async def blind_lookup(session: AsyncSession, request_id: str) -> str | None:
        return None

    service._existing_request_id = blind_lookup  # type: ignore[method-assign]
    with pytest.raises(IntegrityError):
        await service.record_request(log_env.session, env_payload(log_env))


def test_bounded_json_marks_unserializable_values() -> None:
    from agent_host.application.routing_logs import _bounded_json

    circular: dict[str, object] = {}
    circular["self"] = circular
    assert _bounded_json(circular) == {
        "_truncated": True,
        "reason": "not_json_serializable",
    }


async def test_record_request_touches_and_cleans_prefix_entries(
    log_env: LogEnv,
) -> None:
    # Sweep on every ingest so the expired-row cleanup is deterministic.
    service = RoutingRequestLogService(
        object_store=log_env.object_store, bucket=BUCKET, cleanup_probability=1.0
    )
    await service.record_request(
        log_env.session,
        env_payload(log_env, request_id="chatcmpl-turn-1", prefix_hash=TOUCHED_HASH),
    )
    stale = datetime.now(tz=UTC) - timedelta(minutes=30)
    await log_env.session.execute(update(RoutingPrefixEntry).values(updated_at=stale))
    expired = datetime.now(tz=UTC) - timedelta(hours=2)
    log_env.session.add(
        RoutingPrefixEntry(
            prefix_hash="c" * 64,
            router_id=log_env.router_id,
            conversation_id="c-old",
            model="openai/gpt-5.6-sol",
            message_depth=2,
            input_tokens=1,
            cache_read_tokens=0,
            cache_write_tokens=0,
            prompt_tokens=1,
            tool_choice_fp="t" * 64,
            response_format_fp="r" * 64,
            updated_at=expired,
        )
    )
    log_env.session.add_all(
        [
            RoutingSessionPin(
                router_id=log_env.router_id,
                pin_key="pin-idle",
                model="openai/gpt-5.6-sol",
                reasoning_effort="low",
                created_at=expired,
                updated_at=datetime.now(tz=UTC) - timedelta(days=31),
            ),
            RoutingSessionPin(
                router_id=log_env.router_id,
                pin_key="pin-recent",
                model="openai/gpt-5.6-sol",
                reasoning_effort="low",
                created_at=expired,
                updated_at=datetime.now(tz=UTC) - timedelta(days=29),
            ),
        ]
    )
    await log_env.session.commit()

    await service.record_request(
        log_env.session,
        env_payload(
            log_env, request_id="chatcmpl-turn-2", touched_prefix_hash=TOUCHED_HASH
        ),
    )

    entries = {
        entry.prefix_hash: entry
        for entry in (
            (await log_env.session.execute(select(RoutingPrefixEntry))).scalars().all()
        )
    }
    # The expired (>1h) row is cleaned up; the touched row is fresh again.
    assert "c" * 64 not in entries
    touched = entries[TOUCHED_HASH]
    refreshed_at = touched.updated_at
    if refreshed_at.tzinfo is None:
        refreshed_at = refreshed_at.replace(tzinfo=UTC)
    assert datetime.now(tz=UTC) - refreshed_at < timedelta(minutes=5)
    assert PREFIX_HASH in entries
    # Session pins are pruned on the same sweep once idle past 30 days.
    pin_keys = set(
        (await log_env.session.execute(select(RoutingSessionPin.pin_key))).scalars()
    )
    assert pin_keys == {"pin-recent"}


async def test_record_prefix_state_applies_entry_ahead_of_the_report(
    log_env: LogEnv,
) -> None:
    from agent_host.contracts import RoutingPrefixStateIngestPayload

    payload = env_payload(log_env)
    prefix_entry = payload.prefix_entry
    assert prefix_entry is not None
    prefix_entry = prefix_entry.model_copy(update={"loose_prefix_hash": "l" * 64})
    applied = await log_env.service.record_prefix_state(
        log_env.session,
        RoutingPrefixStateIngestPayload(
            organization_id=log_env.organization_id,
            router_id=log_env.router_id,
            received_at=payload.received_at,
            zdr=False,
            prefix_entry=prefix_entry,
        ),
    )
    assert applied is True

    entry = (await log_env.session.execute(select(RoutingPrefixEntry))).scalar_one()
    assert entry.prefix_hash == prefix_entry.prefix_hash
    assert entry.loose_prefix_hash == "l" * 64
    assert entry.conversation_id == "c-123"

    # The full report re-applies the same state later; the freshness guard
    # makes it a no-op instead of a duplicate or a backdate.
    report_payload = payload.model_copy(update={"prefix_entry": prefix_entry})
    result = await log_env.service.record_request(log_env.session, report_payload)
    assert result.created is True
    entries = (await log_env.session.execute(select(RoutingPrefixEntry))).scalars()
    assert len(list(entries)) == 1


async def test_record_prefix_state_rejects_cross_organization_router(
    log_env: LogEnv,
) -> None:
    from agent_host.contracts import RoutingPrefixStateIngestPayload

    payload = env_payload(log_env)
    assert payload.prefix_entry is not None
    with pytest.raises(ValueError):
        await log_env.service.record_prefix_state(
            log_env.session,
            RoutingPrefixStateIngestPayload(
                organization_id="org_other",
                router_id=log_env.router_id,
                received_at=payload.received_at,
                zdr=False,
                prefix_entry=payload.prefix_entry,
            ),
        )


async def test_record_prefix_state_requires_entry_or_touch() -> None:
    from agent_host.contracts import RoutingPrefixStateIngestPayload

    with pytest.raises(ValidationError):
        RoutingPrefixStateIngestPayload(
            organization_id="org_1",
            router_id="rtr_1",
            received_at=datetime.now(tz=UTC),
            zdr=False,
        )


async def test_resolve_returns_recent_and_loose_matched_entries(
    log_env: LogEnv,
) -> None:
    """Lookback and loose-hash matching at the resolve query.

    A 10-minute-old entry is stale for cache warmth but must still resolve
    for conversation identity; a 40-minute-old one is past the lookback. A
    lookup by loose hash alone must find its entry.
    """
    from agent_host.contracts import RoutingPrefixStateIngestPayload

    payload = env_payload(log_env)
    base_entry = payload.prefix_entry
    assert base_entry is not None
    now = datetime.now(tz=UTC)
    for prefix_hash, loose_hash, age in (
        ("f" * 64, "d" * 64, timedelta(minutes=10)),
        ("e" * 64, "c" * 64, timedelta(minutes=40)),
    ):
        await log_env.service.record_prefix_state(
            log_env.session,
            RoutingPrefixStateIngestPayload(
                organization_id=log_env.organization_id,
                router_id=log_env.router_id,
                received_at=now - age,
                zdr=False,
                prefix_entry=base_entry.model_copy(
                    update={
                        "prefix_hash": prefix_hash,
                        "loose_prefix_hash": loose_hash,
                    }
                ),
            ),
        )

    resolved = await log_env.router_service.resolve_router_for_organization(
        log_env.session,
        router_id=log_env.router_id,
        organization_id=log_env.organization_id,
        prefix_hashes=["f" * 64],
    )
    assert resolved is not None
    assert [hit.hash for hit in resolved.prefix_hits] == ["f" * 64]
    assert resolved.prefix_hits[0].loose_hash == "d" * 64

    stale_resolved = await log_env.router_service.resolve_router_for_organization(
        log_env.session,
        router_id=log_env.router_id,
        organization_id=log_env.organization_id,
        prefix_hashes=["e" * 64, "c" * 64],
    )
    assert stale_resolved is not None
    assert stale_resolved.prefix_hits == ()

    loose_resolved = await log_env.router_service.resolve_router_for_organization(
        log_env.session,
        router_id=log_env.router_id,
        organization_id=log_env.organization_id,
        prefix_hashes=["d" * 64],
    )
    assert loose_resolved is not None
    assert [hit.hash for hit in loose_resolved.prefix_hits] == ["f" * 64]


async def test_record_prefix_state_upsert_is_safe_in_both_orders(
    log_env: LogEnv,
) -> None:
    """The fast write and the full report race on the same entry hash.

    The upsert must be atomic and freshness-gated: applying after the full
    report with an older clock is a no-op, and a newer clock advances the
    entry — in either caller order, without aborting either transaction.
    """
    from agent_host.contracts import RoutingPrefixStateIngestPayload

    payload = env_payload(log_env)
    await log_env.service.record_request(log_env.session, payload)
    entry_row = (await log_env.session.execute(select(RoutingPrefixEntry))).scalar_one()
    reported_at = entry_row.updated_at
    base_entry = payload.prefix_entry
    assert base_entry is not None

    stale_applied = await log_env.service.record_prefix_state(
        log_env.session,
        RoutingPrefixStateIngestPayload(
            organization_id=log_env.organization_id,
            router_id=log_env.router_id,
            received_at=payload.received_at - timedelta(seconds=30),
            zdr=False,
            prefix_entry=base_entry.model_copy(update={"prompt_tokens": 1}),
        ),
    )
    assert stale_applied is True
    # The upsert bypasses the ORM; expire the identity map before re-reading
    # (the fixture session uses expire_on_commit=False).
    log_env.session.expire_all()
    entry_row = (await log_env.session.execute(select(RoutingPrefixEntry))).scalar_one()
    assert entry_row.updated_at == reported_at
    assert entry_row.prompt_tokens == 2510

    newer_clock = payload.received_at + timedelta(seconds=30)
    fresh_applied = await log_env.service.record_prefix_state(
        log_env.session,
        RoutingPrefixStateIngestPayload(
            organization_id=log_env.organization_id,
            router_id=log_env.router_id,
            received_at=newer_clock,
            zdr=False,
            prefix_entry=base_entry.model_copy(update={"prompt_tokens": 9999}),
        ),
    )
    assert fresh_applied is True
    log_env.session.expire_all()
    entry_row = (await log_env.session.execute(select(RoutingPrefixEntry))).scalar_one()
    assert entry_row.prompt_tokens == 9999
    assert entry_row.updated_at != reported_at


async def test_prefix_entry_insert_matches_supported_dialects() -> None:
    from types import SimpleNamespace

    from agent_host.application.routing_logs import _prefix_entry_insert

    def session_for(dialect: str) -> object:
        bind = SimpleNamespace(dialect=SimpleNamespace(name=dialect))
        return SimpleNamespace(get_bind=lambda: bind)

    for dialect in ("postgresql", "sqlite"):
        statement = _prefix_entry_insert(session_for(dialect))  # type: ignore[arg-type]
        assert "on_conflict_do_update" in dir(statement)
    with pytest.raises(RuntimeError):
        _prefix_entry_insert(session_for("mysql"))  # type: ignore[arg-type]


async def test_record_prefix_state_returns_false_on_constraint_race(
    log_env: LogEnv,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from agent_host.contracts import RoutingPrefixStateIngestPayload

    payload = env_payload(log_env)
    assert payload.prefix_entry is not None

    from sqlalchemy.exc import IntegrityError as IntegrityErrorType

    async def raise_integrity_error(*args: object, **kwargs: object) -> None:
        raise IntegrityErrorType("stmt", None, Exception("constraint race"))

    monkeypatch.setattr(log_env.service, "_apply_prefix_state", raise_integrity_error)
    applied = await log_env.service.record_prefix_state(
        log_env.session,
        RoutingPrefixStateIngestPayload(
            organization_id=log_env.organization_id,
            router_id=log_env.router_id,
            received_at=payload.received_at,
            zdr=False,
            prefix_entry=payload.prefix_entry,
        ),
    )
    assert applied is False


async def test_record_pending_lease_stamps_and_clears_conversation_rows(
    log_env: LogEnv,
) -> None:
    from agent_host.contracts import (
        RoutingPendingLeaseBody,
        RoutingPendingLeaseIngestPayload,
    )

    await log_env.service.record_request(log_env.session, env_payload(log_env))

    stamped = await log_env.service.record_pending_lease(
        log_env.session,
        RoutingPendingLeaseIngestPayload(
            router_id=log_env.router_id,
            conversation_id="c-123",
            decided_at_depth=4,
            pending_lease=RoutingPendingLeaseBody(
                model="openai/gpt-test",
                reasoning_effort="medium",
                turns=10,
                reason="policy leased for 10 turns",
                output_text='<think>hard task</think>{"action":"B","turns":10}',
            ),
        ),
    )
    assert stamped == 1
    log_env.session.expire_all()
    entry = (await log_env.session.execute(select(RoutingPrefixEntry))).scalar_one()
    assert entry.pending_lease_model == "openai/gpt-test"
    assert entry.pending_lease_reasoning_effort == "medium"
    assert entry.pending_lease_turns == 10
    assert entry.pending_lease_reason == "policy leased for 10 turns"
    assert entry.pending_lease_output_text == (
        '<think>hard task</think>{"action":"B","turns":10}'
    )

    cleared = await log_env.service.record_pending_lease(
        log_env.session,
        RoutingPendingLeaseIngestPayload(
            router_id=log_env.router_id,
            conversation_id="c-123",
            decided_at_depth=6,
            pending_lease=None,
        ),
    )
    assert cleared == 1
    log_env.session.expire_all()
    entry = (await log_env.session.execute(select(RoutingPrefixEntry))).scalar_one()
    assert entry.pending_lease_model is None
    assert entry.pending_lease_turns is None
    assert entry.pending_lease_reason is None
    assert entry.pending_lease_output_text is None


async def test_record_pending_lease_scrubs_reasons_for_zdr_routers(
    log_env: LogEnv,
) -> None:
    from agent_host.contracts import (
        RoutingPendingLeaseBody,
        RoutingPendingLeaseIngestPayload,
    )

    await log_env.service.record_request(log_env.session, env_payload(log_env))
    await log_env.session.execute(
        update(ModelRouter).where(ModelRouter.id == log_env.router_id).values(zdr=True)
    )
    await log_env.session.commit()

    stamped = await log_env.service.record_pending_lease(
        log_env.session,
        RoutingPendingLeaseIngestPayload(
            router_id=log_env.router_id,
            conversation_id="c-123",
            decided_at_depth=4,
            pending_lease=RoutingPendingLeaseBody(
                model="openai/gpt-test",
                reasoning_effort="off",
                turns=5,
                reason="never persisted",
                output_text="<think>never persisted either</think>",
            ),
        ),
    )
    assert stamped == 1
    log_env.session.expire_all()
    entry = (await log_env.session.execute(select(RoutingPrefixEntry))).scalar_one()
    assert entry.pending_lease_model == "openai/gpt-test"
    assert entry.pending_lease_reason is None
    assert entry.pending_lease_output_text is None


async def test_record_pending_lease_ignores_other_conversations(
    log_env: LogEnv,
) -> None:
    from agent_host.contracts import (
        RoutingPendingLeaseBody,
        RoutingPendingLeaseIngestPayload,
    )

    await log_env.service.record_request(log_env.session, env_payload(log_env))

    stamped = await log_env.service.record_pending_lease(
        log_env.session,
        RoutingPendingLeaseIngestPayload(
            router_id=log_env.router_id,
            conversation_id="different-conversation",
            decided_at_depth=4,
            pending_lease=RoutingPendingLeaseBody(
                model="openai/gpt-test",
                reasoning_effort="medium",
                turns=10,
                reason=None,
            ),
        ),
    )
    assert stamped == 0
    log_env.session.expire_all()
    entry = (await log_env.session.execute(select(RoutingPrefixEntry))).scalar_one()
    assert entry.pending_lease_model is None


async def test_record_pending_lease_fences_out_stale_writes(
    log_env: LogEnv,
) -> None:
    from agent_host.contracts import (
        RoutingPendingLeaseBody,
        RoutingPendingLeaseIngestPayload,
    )

    await log_env.service.record_request(log_env.session, env_payload(log_env))

    def payload(depth: int, model: str | None) -> RoutingPendingLeaseIngestPayload:
        return RoutingPendingLeaseIngestPayload(
            router_id=log_env.router_id,
            conversation_id="c-123",
            decided_at_depth=depth,
            pending_lease=None
            if model is None
            else RoutingPendingLeaseBody(
                model=model, reasoning_effort="medium", turns=10, reason=None
            ),
        )

    # Adoption clears at depth 6; a slow prefetch decided at depth 4 must not
    # resurrect its stale stamp.
    assert (
        await log_env.service.record_pending_lease(log_env.session, payload(6, None))
        == 1
    )
    assert (
        await log_env.service.record_pending_lease(
            log_env.session, payload(4, "openai/stale")
        )
        == 0
    )
    log_env.session.expire_all()
    entry = (await log_env.session.execute(select(RoutingPrefixEntry))).scalar_one()
    assert entry.pending_lease_model is None

    # The next cycle's prefetch, decided deeper, lands.
    assert (
        await log_env.service.record_pending_lease(
            log_env.session, payload(8, "openai/fresh")
        )
        == 1
    )
    log_env.session.expire_all()
    entry = (await log_env.session.execute(select(RoutingPrefixEntry))).scalar_one()
    assert entry.pending_lease_model == "openai/fresh"


async def test_record_pending_lease_fence_covers_rows_appended_after_a_clear(
    log_env: LogEnv,
) -> None:
    from agent_host.contracts import (
        RoutingPendingLeaseBody,
        RoutingPendingLeaseIngestPayload,
    )

    await log_env.service.record_request(log_env.session, env_payload(log_env))
    # Adoption clears at depth 6, then the next turn appends a new row.
    assert (
        await log_env.service.record_pending_lease(
            log_env.session,
            RoutingPendingLeaseIngestPayload(
                router_id=log_env.router_id,
                conversation_id="c-123",
                decided_at_depth=6,
                pending_lease=None,
            ),
        )
        == 1
    )
    appended = env_payload(log_env, request_id="chatcmpl-after-clear")
    prefix_entry = appended.prefix_entry
    assert prefix_entry is not None
    appended = appended.model_copy(
        update={
            "prefix_entry": prefix_entry.model_copy(
                update={"prefix_hash": "d" * 64, "lease_depth": 7}
            )
        }
    )
    await log_env.service.record_request(log_env.session, appended)

    # The slow stale prefetch (decided at depth 4) must not stamp the new row.
    stale = await log_env.service.record_pending_lease(
        log_env.session,
        RoutingPendingLeaseIngestPayload(
            router_id=log_env.router_id,
            conversation_id="c-123",
            decided_at_depth=4,
            pending_lease=RoutingPendingLeaseBody(
                model="openai/stale", reasoning_effort="medium", turns=5, reason=None
            ),
        ),
    )
    assert stale == 0
    log_env.session.expire_all()
    rows = (await log_env.session.execute(select(RoutingPrefixEntry))).scalars().all()
    assert all(row.pending_lease_model is None for row in rows)


async def test_record_pending_lease_clips_runaway_output_text(
    log_env: LogEnv,
) -> None:
    from agent_host.application.routing_logs import (
        PENDING_LEASE_OUTPUT_TEXT_MAX_CHARS,
    )
    from agent_host.contracts import (
        RoutingPendingLeaseBody,
        RoutingPendingLeaseIngestPayload,
    )

    await log_env.service.record_request(log_env.session, env_payload(log_env))
    await log_env.service.record_pending_lease(
        log_env.session,
        RoutingPendingLeaseIngestPayload(
            router_id=log_env.router_id,
            conversation_id="c-123",
            decided_at_depth=4,
            pending_lease=RoutingPendingLeaseBody(
                model="openai/gpt-test",
                reasoning_effort="medium",
                turns=10,
                reason="clipped trace",
                output_text="x" * (PENDING_LEASE_OUTPUT_TEXT_MAX_CHARS + 500),
            ),
        ),
    )
    log_env.session.expire_all()
    entry = (await log_env.session.execute(select(RoutingPrefixEntry))).scalar_one()
    assert entry.pending_lease_output_text is not None
    assert len(entry.pending_lease_output_text) <= PENDING_LEASE_OUTPUT_TEXT_MAX_CHARS


async def test_record_imported_request_strips_routing_and_cost(
    log_env: LogEnv,
) -> None:
    report = env_payload(log_env, request_id="imp_direct").model_dump(mode="json")
    report.pop("router_id")
    result = await log_env.service.record_imported_request(
        log_env.session,
        organization_id=log_env.organization_id,
        user_id=log_env.user_id,
        report=report,
    )
    assert result.created is True

    row = (
        await log_env.session.execute(
            select(RoutingRequest).where(RoutingRequest.request_id == "imp_direct")
        )
    ).scalar_one()
    router = await log_env.session.get(ModelRouter, row.router_id)
    assert router is not None and router.name == "Imported"
    assert row.router_id != log_env.router_id
    assert row.selector_reason is None
    assert row.provider_total_cost_usd is None
    assert (await log_env.session.execute(select(CostEvent))).scalars().all() == []


async def test_record_imported_request_rejects_unknown_organization(
    log_env: LogEnv,
) -> None:
    report = env_payload(log_env, request_id="imp_orphan").model_dump(mode="json")
    report.pop("router_id")
    with pytest.raises(ValueError, match="does not exist"):
        await log_env.service.record_imported_request(
            log_env.session,
            organization_id="org_missing",
            user_id=log_env.user_id,
            report=report,
        )
