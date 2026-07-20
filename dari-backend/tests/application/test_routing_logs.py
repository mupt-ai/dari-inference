from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool
from pydantic import ValidationError
import pytest

from agent_host.application import (
    OrganizationAccessError,
    OrganizationNotFoundError,
    OrganizationService,
    RoutingRequestLogService,
)
from agent_host.application.routing import ModelRouterService
from agent_host.contracts import (
    BootstrapUserRequest,
    CreateOrganizationApiKeyRequest,
    RoutingPrefixEntryIngest,
    RoutingProviderCallIngest,
    RoutingRequestIngestPayload,
    RoutingSelectorCandidateIngest,
    RoutingSelectorIngest,
    RoutingSelectorIngestEval,
    RoutingUsageIngest,
)
from agent_host.db import (
    ModelRouter,
    OrganizationApiKey,
    RoutingPrefixEntry,
    RoutingRequest,
    metadata,
)
from agent_host.execution import InMemoryObjectStore, InsecureTestCredentialCipher

BUCKET = "test-routing-logs"
PREFIX_HASH = "a" * 64
TOUCHED_HASH = "b" * 64
BLOB_KINDS = (
    "client_request",
    "client_response",
    "selector_prompt",
    "selector_output",
)


class _UnexpectedInvitationEmailSender:
    async def send_organization_invitation(self, invitation: object) -> None:
        raise AssertionError("this test should not send invitation emails")


async def _build_sqlite_engine_and_factory() -> tuple[
    AsyncEngine, async_sessionmaker[AsyncSession]
]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", poolclass=StaticPool)
    async with engine.begin() as connection:
        await connection.run_sync(metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    return engine, session_factory


async def _bootstrap_org_and_router(
    session: AsyncSession,
    object_store: InMemoryObjectStore,
) -> tuple[ModelRouterService, str, str, str, str]:
    organization_service = OrganizationService(
        invitation_email_sender=_UnexpectedInvitationEmailSender(),
    )
    router_service = ModelRouterService(
        cipher=InsecureTestCredentialCipher(),
        organization_service=organization_service,
        object_store=object_store,
    )
    bootstrapped = await organization_service.bootstrap_user(
        session,
        BootstrapUserRequest(
            supabase_user_id="sup_routing_logs",
            email="routing-logs@example.test",
            display_name="Routing Logs",
        ),
    )
    organization_id = bootstrapped.organizations[0].id
    router = await router_service.create_router(
        session,
        organization_id,
        user_id=bootstrapped.user_id,
        name="Log Router",
        enabled_models=["openai/gpt-4.1-mini"],
        provider_keys={"openai": "sk-openai"},
    )
    api_key = await organization_service.create_api_key(
        session,
        organization_id,
        CreateOrganizationApiKeyRequest(label="Routing Logs", key_type="routing"),
        user_id=bootstrapped.user_id,
    )
    return (
        router_service,
        organization_id,
        router.id,
        bootstrapped.user_id,
        api_key.metadata.id,
    )


@dataclass(frozen=True, slots=True)
class LogEnv:
    session: AsyncSession
    object_store: InMemoryObjectStore
    service: RoutingRequestLogService
    router_service: ModelRouterService
    organization_id: str
    router_id: str
    user_id: str
    api_key_id: str


@pytest.fixture
async def log_env() -> AsyncIterator[LogEnv]:
    engine, session_factory = await _build_sqlite_engine_and_factory()
    object_store = InMemoryObjectStore()
    service = RoutingRequestLogService(object_store=object_store, bucket=BUCKET)
    async with session_factory() as session:
        (
            router_service,
            organization_id,
            router_id,
            user_id,
            api_key_id,
        ) = await _bootstrap_org_and_router(session, object_store)
        yield LogEnv(
            session=session,
            object_store=object_store,
            service=service,
            router_service=router_service,
            organization_id=organization_id,
            router_id=router_id,
            user_id=user_id,
            api_key_id=api_key_id,
        )
    await engine.dispose()


def _payload(
    *,
    organization_id: str,
    router_id: str,
    request_id: str = "chatcmpl-test-1",
    client_request_id: str | None = None,
    api_key_id: str | None = None,
    attributed_user_id: str | None = None,
    source_protocol: str | None = None,
    request_kind: str | None = None,
    zdr: bool = False,
    prefix_hash: str = PREFIX_HASH,
    touched_prefix_hash: str | None = None,
) -> RoutingRequestIngestPayload:
    usage = RoutingUsageIngest(
        input_tokens=10,
        cache_read_tokens=2000,
        cache_write_tokens=500,
        output_tokens=40,
        total_tokens=2550,
        input_cost_usd=Decimal("0.00003"),
        cache_read_cost_usd=Decimal("0.0006"),
        cache_write_cost_usd=Decimal("0.001875"),
        output_cost_usd=Decimal("0.0006"),
        total_cost_usd=Decimal("0.003105"),
        pricing_known=True,
    )
    return RoutingRequestIngestPayload(
        request_id=request_id,
        client_request_id=client_request_id,
        organization_id=organization_id,
        router_id=router_id,
        api_key_id=api_key_id,
        attributed_user_id=attributed_user_id,
        source_protocol=source_protocol,
        request_kind=request_kind,
        received_at=datetime.now(tz=UTC),
        completed_at=datetime.now(tz=UTC),
        stream=False,
        zdr=zdr,
        status="completed",
        error_message="provider said no: sk-secretkey123 " + "x" * 3000,
        conversation_id="c-123",
        prefix_match_depth=2,
        prefix_warm_tokens=2000,
        message_count=3,
        has_tools=False,
        request_metadata={"message_roles": ["system", "user", "assistant"]},
        selected_model="anthropic/claude-sonnet-4-6",
        selected_provider="anthropic",
        provider_key_source="user",
        selector_latency_ms=120,
        provider_latency_ms=900,
        total_latency_ms=1100,
        client_request_json='{"model":"dari/routing"}',
        client_response_json='{"object":"chat.completion"}',
        selector=RoutingSelectorIngest(
            selector_model="openai/gpt-5.4-nano",
            candidate_models=[
                RoutingSelectorCandidateIngest(
                    model="anthropic/claude-sonnet-4-6", thinking_level="high"
                ),
                RoutingSelectorCandidateIngest(
                    model="openai/gpt-4.1-mini", thinking_level="off"
                ),
            ],
            evals=[RoutingSelectorIngestEval(id="evl_1", name="Benchmark")],
            cost_estimates=[
                {
                    "model": "anthropic/claude-sonnet-4-6",
                    "warm_tokens": 2000,
                    "pricing_known": True,
                }
            ],
            previous_model="anthropic/claude-sonnet-4-6",
            reason="warm cache",
            prompt_json='{"messages":[]}',
            output_text='{"selected_model":"anthropic/claude-sonnet-4-6"}',
            usage=usage,
        ),
        provider_call=RoutingProviderCallIngest(
            stop_reason="stop",
            usage=usage,
        ),
        decision_details={
            "type": "slm",
            "note": "test",
            "selected_reasoning_effort": "high",
        },
        prefix_entry=RoutingPrefixEntryIngest(
            prefix_hash=prefix_hash,
            conversation_id="c-123",
            model="anthropic/claude-sonnet-4-6",
            message_depth=4,
            block_depth=3,
            input_tokens=10,
            cache_read_tokens=2000,
            cache_write_tokens=500,
            prompt_tokens=2510,
            tool_choice_fp="t" * 64,
            response_format_fp="r" * 64,
            reasoning_bucket="high",
            reason="warm cache",
        ),
        touched_prefix_hash=touched_prefix_hash,
    )


def _env_payload(env: LogEnv, **overrides: object) -> RoutingRequestIngestPayload:
    return _payload(
        organization_id=env.organization_id,
        router_id=env.router_id,
        api_key_id=env.api_key_id,
        attributed_user_id=env.user_id,
        **overrides,  # type: ignore[arg-type]
    )


async def test_record_request_writes_row_blobs_and_prefix_entry(
    log_env: LogEnv,
) -> None:
    result = await log_env.service.record_request(
        log_env.session, _env_payload(log_env)
    )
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
    assert row.api_key_id == log_env.api_key_id
    assert row.attributed_user_id == log_env.user_id
    assert row.selector_model == "openai/gpt-5.4-nano"
    assert row.selector_evals == [{"id": "evl_1", "name": "Benchmark"}]
    assert row.selector_previous_model == "anthropic/claude-sonnet-4-6"
    assert row.selector_pricing_known is True
    assert row.selector_cache_read_tokens == 2000

    assert row.provider_stop_reason == "stop"
    assert row.decision_details == {
        "type": "slm",
        "note": "test",
        "selected_reasoning_effort": "high",
    }
    # Truncated to 2000 chars (secret scrubbing happens reporter-side).
    assert row.error_message is not None
    assert len(row.error_message) == 2000
    assert row.provider_cache_read_tokens == 2000
    assert row.provider_total_cost_usd == Decimal("0.003105")
    assert row.provider_pricing_known is True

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
    assert entry.reasoning_bucket == "high"


async def test_record_request_persists_client_correlation_and_activity_shape(
    log_env: LogEnv,
) -> None:
    result = await log_env.service.record_request(
        log_env.session,
        _env_payload(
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


async def test_record_request_rejects_api_key_from_another_organization(
    log_env: LogEnv,
) -> None:
    organization_service = OrganizationService(
        invitation_email_sender=_UnexpectedInvitationEmailSender(),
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
            _env_payload(log_env).model_copy(
                update={"api_key_id": other_key.metadata.id}
            ),
        )


async def test_record_request_keeps_request_time_attribution(
    log_env: LogEnv,
) -> None:
    result = await log_env.service.record_request(
        log_env.session,
        _env_payload(log_env, request_id="chatcmpl-attribution-snapshot"),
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
        log_env.session, _env_payload(log_env, zdr=True)
    )
    assert result.created is True

    row = (await log_env.session.execute(select(RoutingRequest))).scalar_one()
    assert row.zdr is True
    assert row.blob_bucket is None
    assert row.request_blob_key is None
    assert row.response_blob_key is None
    assert row.selector_prompt_blob_key is None
    assert row.selector_output_blob_key is None
    # Metadata, tokens, and costs are still recorded; reasons are not,
    # because selector reasons paraphrase user content.
    assert row.selector_input_tokens == 10
    assert row.provider_total_cost_usd == Decimal("0.003105")
    assert row.selector_reason is None
    assert row.error_message is None
    assert row.request_metadata == {"message_roles": ["system", "user", "assistant"]}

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
    oversized = _env_payload(log_env).model_copy(
        update={"decision_details": {"blob": "x" * (70 * 1024)}}
    )
    result = await log_env.service.record_request(log_env.session, oversized)
    row = (await log_env.session.execute(select(RoutingRequest))).scalar_one()
    assert result.created is True
    assert row.decision_details is not None
    assert row.decision_details["_truncated"] is True
    assert row.decision_details["size_bytes"] > 64 * 1024
    # Bounded columns never reject the row.
    assert row.status == "completed"


async def test_record_request_is_idempotent_on_request_id(log_env: LogEnv) -> None:
    first = await log_env.service.record_request(log_env.session, _env_payload(log_env))
    replay = await log_env.service.record_request(
        log_env.session, _env_payload(log_env)
    )
    assert replay.id == first.id
    assert replay.created is False
    requests = (await log_env.session.execute(select(RoutingRequest))).scalars().all()
    assert len(requests) == 1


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
        log_env.session, _env_payload(log_env)
    )
    assert result.created is True

    row = (await log_env.session.execute(select(RoutingRequest))).scalar_one()
    assert row.zdr is True
    assert row.blob_bucket is None
    assert row.request_blob_key is None
    assert row.error_message is None
    assert row.selector_reason is None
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
        log_env.session, _env_payload(log_env, request_id="chatcmpl-retry-late")
    )
    fresh = (await log_env.session.execute(select(RoutingPrefixEntry))).scalar_one()
    fresh_updated_at = fresh.updated_at

    stale_payload = _env_payload(log_env, request_id="chatcmpl-retry-early")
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
    payload = _payload(organization_id="org_x", router_id="rtr_x")
    data = payload.model_dump()
    data["received_at"] = datetime(2026, 6, 10, 12, 0, 0)  # noqa: DTZ001 - naive on purpose
    with pytest.raises(ValidationError):
        RoutingRequestIngestPayload.model_validate(data)


def test_ingest_payload_ignores_fields_from_older_routing_revisions() -> None:
    data = _payload(organization_id="org_x", router_id="rtr_x").model_dump()
    data["instructions_present"] = True

    parsed = RoutingRequestIngestPayload.model_validate(data)

    assert "instructions_present" not in parsed.model_dump()


async def test_record_request_concurrent_loser_deletes_its_blobs(
    log_env: LogEnv,
) -> None:
    service = log_env.service
    winner = await service.record_request(log_env.session, _env_payload(log_env))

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
    loser_payload = _env_payload(log_env).model_copy(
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
    await service.record_request(log_env.session, _env_payload(log_env))

    # With the idempotency lookup blinded, the duplicate insert raises and no
    # winning row is found afterwards — the error must propagate.
    async def blind_lookup(session: AsyncSession, request_id: str) -> str | None:
        return None

    service._existing_request_id = blind_lookup  # type: ignore[method-assign]
    with pytest.raises(IntegrityError):
        await service.record_request(log_env.session, _env_payload(log_env))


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
        _env_payload(log_env, request_id="chatcmpl-turn-1", prefix_hash=TOUCHED_HASH),
    )
    stale = datetime.now(tz=UTC) - timedelta(minutes=30)
    await log_env.session.execute(update(RoutingPrefixEntry).values(updated_at=stale))
    expired = datetime.now(tz=UTC) - timedelta(hours=2)
    log_env.session.add(
        RoutingPrefixEntry(
            prefix_hash="c" * 64,
            router_id=log_env.router_id,
            conversation_id="c-old",
            model="openai/gpt-4.1-mini",
            message_depth=2,
            input_tokens=1,
            cache_read_tokens=0,
            cache_write_tokens=0,
            prompt_tokens=1,
            block_depth=2,
            tool_choice_fp="t" * 64,
            response_format_fp="r" * 64,
            updated_at=expired,
        )
    )
    await log_env.session.commit()

    await service.record_request(
        log_env.session,
        _env_payload(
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


async def test_list_router_requests_strips_message_roles(log_env: LogEnv) -> None:
    await log_env.service.record_request(log_env.session, _env_payload(log_env))

    page = await log_env.router_service.list_router_requests(
        log_env.session,
        log_env.organization_id,
        log_env.router_id,
        user_id=log_env.user_id,
    )
    assert len(page.requests) == 1
    summary = page.requests[0]
    assert "message_roles" not in summary.request_metadata
    assert summary.stored_content.client_request is True


async def test_get_router_request_client_payload_streams_blob(
    log_env: LogEnv,
) -> None:
    result = await log_env.service.record_request(
        log_env.session, _env_payload(log_env)
    )

    payload = await log_env.router_service.get_router_request_client_payload(
        log_env.session,
        log_env.organization_id,
        log_env.router_id,
        result.id,
        user_id=log_env.user_id,
    )
    assert payload.content_type == "application/json"
    body = b"".join([chunk async for chunk in payload.chunks])
    assert body == b'{"model":"dari/routing"}'


async def test_get_router_request_client_payload_zdr_not_found(
    log_env: LogEnv,
) -> None:
    result = await log_env.service.record_request(
        log_env.session, _env_payload(log_env, zdr=True)
    )

    with pytest.raises(OrganizationNotFoundError):
        await log_env.router_service.get_router_request_client_payload(
            log_env.session,
            log_env.organization_id,
            log_env.router_id,
            result.id,
            user_id=log_env.user_id,
        )


async def test_zdr_toggle_scrubs_existing_requests(log_env: LogEnv) -> None:
    # Requests logged before a router toggles ZDR on keep their blobs and
    # content fields; the read paths must scrub them once the router is ZDR.
    result = await log_env.service.record_request(
        log_env.session, _env_payload(log_env)
    )
    await log_env.session.execute(
        update(ModelRouter).where(ModelRouter.id == log_env.router_id).values(zdr=True)
    )

    page = await log_env.router_service.list_router_requests(
        log_env.session,
        log_env.organization_id,
        log_env.router_id,
        user_id=log_env.user_id,
    )
    summary = page.requests[0]
    assert summary.error_message is None
    assert summary.selector is not None
    assert summary.selector.reason is None
    assert summary.stored_content.client_request is False
    assert summary.stored_content.client_response is False
    assert summary.stored_content.selector_prompt is False
    assert summary.stored_content.selector_output is False

    with pytest.raises(OrganizationNotFoundError):
        await log_env.router_service.get_router_request_client_payload(
            log_env.session,
            log_env.organization_id,
            log_env.router_id,
            result.id,
            user_id=log_env.user_id,
        )


async def test_get_router_request_client_payload_isolation(log_env: LogEnv) -> None:
    result = await log_env.service.record_request(
        log_env.session, _env_payload(log_env)
    )
    other_router = await log_env.router_service.create_router(
        log_env.session,
        log_env.organization_id,
        user_id=log_env.user_id,
        name="Other Router",
        enabled_models=["openai/gpt-4.1-mini"],
        provider_keys={"openai": "sk-openai"},
    )

    # Unknown request id.
    with pytest.raises(OrganizationNotFoundError):
        await log_env.router_service.get_router_request_client_payload(
            log_env.session,
            log_env.organization_id,
            log_env.router_id,
            "rreq_missing",
            user_id=log_env.user_id,
        )
    # Request belongs to a different router.
    with pytest.raises(OrganizationNotFoundError):
        await log_env.router_service.get_router_request_client_payload(
            log_env.session,
            log_env.organization_id,
            other_router.id,
            result.id,
            user_id=log_env.user_id,
        )


async def test_get_router_request_client_payload_missing_blob(
    log_env: LogEnv,
) -> None:
    result = await log_env.service.record_request(
        log_env.session, _env_payload(log_env)
    )
    row = (await log_env.session.execute(select(RoutingRequest))).scalar_one()
    assert row.request_blob_key is not None
    await log_env.object_store.delete_object(
        bucket=BUCKET, object_key=row.request_blob_key
    )

    with pytest.raises(OrganizationNotFoundError):
        await log_env.router_service.get_router_request_client_payload(
            log_env.session,
            log_env.organization_id,
            log_env.router_id,
            result.id,
            user_id=log_env.user_id,
        )


async def test_get_router_request_client_payload_requires_object_store(
    log_env: LogEnv,
) -> None:
    result = await log_env.service.record_request(
        log_env.session, _env_payload(log_env)
    )
    service_without_store = ModelRouterService(
        cipher=InsecureTestCredentialCipher(),
        organization_service=OrganizationService(
            invitation_email_sender=_UnexpectedInvitationEmailSender(),
        ),
    )

    with pytest.raises(RuntimeError):
        await service_without_store.get_router_request_client_payload(
            log_env.session,
            log_env.organization_id,
            log_env.router_id,
            result.id,
            user_id=log_env.user_id,
        )


async def test_router_request_endpoints_require_membership(log_env: LogEnv) -> None:
    result = await log_env.service.record_request(
        log_env.session, _env_payload(log_env)
    )
    organization_service = OrganizationService(
        invitation_email_sender=_UnexpectedInvitationEmailSender(),
    )
    outsider = await organization_service.bootstrap_user(
        log_env.session,
        BootstrapUserRequest(
            supabase_user_id="sup_routing_logs_outsider",
            email="outsider@example.test",
            display_name="Outsider",
        ),
    )

    with pytest.raises(OrganizationAccessError):
        await log_env.router_service.list_router_requests(
            log_env.session,
            log_env.organization_id,
            log_env.router_id,
            user_id=outsider.user_id,
        )
    with pytest.raises(OrganizationAccessError):
        await log_env.router_service.get_router_request_client_payload(
            log_env.session,
            log_env.organization_id,
            log_env.router_id,
            result.id,
            user_id=outsider.user_id,
        )


async def test_list_router_requests_pagination(log_env: LogEnv) -> None:
    ids = []
    base = datetime.now(tz=UTC)
    for index in range(3):
        result = await log_env.service.record_request(
            log_env.session,
            _env_payload(log_env, request_id=f"chatcmpl-page-{index}"),
        )
        ids.append(result.id)
        # server_default=func.now() ties within the transaction; stagger
        # created_at so the ordering assertion is deterministic.
        await log_env.session.execute(
            update(RoutingRequest)
            .where(RoutingRequest.id == result.id)
            .values(created_at=base + timedelta(seconds=index))
        )

    first = await log_env.router_service.list_router_requests(
        log_env.session,
        log_env.organization_id,
        log_env.router_id,
        user_id=log_env.user_id,
        limit=2,
    )
    assert [request.id for request in first.requests] == [ids[2], ids[1]]
    assert first.next_offset == 2

    second = await log_env.router_service.list_router_requests(
        log_env.session,
        log_env.organization_id,
        log_env.router_id,
        user_id=log_env.user_id,
        limit=2,
        offset=first.next_offset,
    )
    assert [request.id for request in second.requests] == [ids[0]]
    assert second.next_offset is None

    with pytest.raises(ValueError):
        await log_env.router_service.list_router_requests(
            log_env.session,
            log_env.organization_id,
            log_env.router_id,
            user_id=log_env.user_id,
            limit=0,
        )
    with pytest.raises(ValueError):
        await log_env.router_service.list_router_requests(
            log_env.session,
            log_env.organization_id,
            log_env.router_id,
            user_id=log_env.user_id,
            offset=-1,
        )
