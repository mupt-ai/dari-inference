from __future__ import annotations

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
    OrganizationService,
    RoutingRequestLogService,
)
from agent_host.application.routing import ModelRouterService
from agent_host.contracts import (
    BootstrapUserRequest,
    RoutingPrefixEntryIngest,
    RoutingProviderCallIngest,
    RoutingRequestIngestPayload,
    RoutingSelectorIngest,
    RoutingSelectorIngestEval,
    RoutingUsageIngest,
)
from agent_host.db import ModelRouter, RoutingPrefixEntry, RoutingRequest, metadata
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
    return engine, async_sessionmaker(engine, expire_on_commit=False)


async def _bootstrap_org_and_router(
    session: AsyncSession,
) -> tuple[str, str]:
    organization_service = OrganizationService(
        invitation_email_sender=_UnexpectedInvitationEmailSender(),
        auto_approve_new_users=True,
    )
    router_service = ModelRouterService(
        cipher=InsecureTestCredentialCipher(),
        organization_service=organization_service,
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
    return organization_id, router.id


def _payload(
    *,
    organization_id: str,
    router_id: str,
    request_id: str = "chatcmpl-test-1",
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
        organization_id=organization_id,
        router_id=router_id,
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
        instructions_present=False,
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
            candidate_models=["anthropic/claude-sonnet-4-6", "openai/gpt-4.1-mini"],
            evals=[RoutingSelectorIngestEval(id="evl_1", name="Benchmark")],
            cost_estimates=[
                {
                    "model": "anthropic/claude-sonnet-4-6",
                    "cache_state": "warm",
                    "pricing_known": True,
                }
            ],
            previous_model="anthropic/claude-sonnet-4-6",
            selected_model="anthropic/claude-sonnet-4-6",
            reason="warm cache",
            prompt_json='{"messages":[]}',
            output_text='{"selected_model":"anthropic/claude-sonnet-4-6"}',
            usage=usage,
            latency_ms=120,
        ),
        provider_call=RoutingProviderCallIngest(
            model="anthropic/claude-sonnet-4-6",
            provider="anthropic",
            provider_key_source="user",
            stop_reason="stop",
            usage=usage,
            latency_ms=900,
        ),
        decision_details={"type": "slm", "note": "test"},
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
            reason="warm cache",
        ),
        touched_prefix_hash=touched_prefix_hash,
    )


@pytest.mark.asyncio
async def test_record_request_writes_row_blobs_and_prefix_entry() -> None:
    engine, session_factory = await _build_sqlite_engine_and_factory()
    object_store = InMemoryObjectStore()
    service = RoutingRequestLogService(object_store=object_store, bucket=BUCKET)
    try:
        async with session_factory() as session:
            organization_id, router_id = await _bootstrap_org_and_router(session)
            result = await service.record_request(
                session,
                _payload(organization_id=organization_id, router_id=router_id),
            )
            assert result.created is True

            row = (await session.execute(select(RoutingRequest))).scalar_one()
            assert row.id == result.id
            assert row.status == "completed"
            assert row.zdr is False
            assert row.conversation_id == "c-123"
            assert row.blob_bucket == BUCKET

            assert row.selector_model == "openai/gpt-5.4-nano"
            assert row.selector_evals == [{"id": "evl_1", "name": "Benchmark"}]
            assert row.selector_previous_model == "anthropic/claude-sonnet-4-6"
            assert row.selector_pricing_known is True
            assert row.selector_cache_read_tokens == 2000

            assert row.provider_stop_reason == "stop"
            assert row.decision_details == {"type": "slm", "note": "test"}
            # Scrubbed (second layer behind the reporter) and truncated.
            assert row.error_message is not None
            assert len(row.error_message) == 2000
            assert "sk-secretkey123" not in row.error_message
            assert "sk-…" in row.error_message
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
                assert key == f"routing/{organization_id}/{result.id}/{kind}.json"
                stored = await object_store.get_object_metadata(
                    bucket=BUCKET, object_key=key
                )
                assert stored is not None

            entry = (await session.execute(select(RoutingPrefixEntry))).scalar_one()
            assert entry.prefix_hash == PREFIX_HASH
            assert entry.router_id == router_id
            assert entry.prompt_tokens == 2510
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_record_request_zdr_skips_blobs_but_keeps_row() -> None:
    engine, session_factory = await _build_sqlite_engine_and_factory()
    object_store = InMemoryObjectStore()
    service = RoutingRequestLogService(object_store=object_store, bucket=BUCKET)
    try:
        async with session_factory() as session:
            organization_id, router_id = await _bootstrap_org_and_router(session)
            result = await service.record_request(
                session,
                _payload(
                    organization_id=organization_id,
                    router_id=router_id,
                    zdr=True,
                ),
            )
            assert result.created is True

            row = (await session.execute(select(RoutingRequest))).scalar_one()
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
            assert row.request_metadata == {
                "message_roles": ["system", "user", "assistant"]
            }

            for kind in BLOB_KINDS:
                stored = await object_store.get_object_metadata(
                    bucket=BUCKET,
                    object_key=f"routing/{organization_id}/{result.id}/{kind}.json",
                )
                assert stored is None

            entry = (await session.execute(select(RoutingPrefixEntry))).scalar_one()
            assert entry.prefix_hash == PREFIX_HASH
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_record_request_replaces_oversized_json_with_sentinel() -> None:
    engine, session_factory = await _build_sqlite_engine_and_factory()
    object_store = InMemoryObjectStore()
    service = RoutingRequestLogService(object_store=object_store, bucket=BUCKET)
    try:
        async with session_factory() as session:
            organization_id, router_id = await _bootstrap_org_and_router(session)
            payload = _payload(organization_id=organization_id, router_id=router_id)
            oversized = payload.model_copy(
                update={
                    "decision_details": {"blob": "x" * (70 * 1024)},
                }
            )
            result = await service.record_request(session, oversized)
            row = (await session.execute(select(RoutingRequest))).scalar_one()
            assert result.created is True
            assert row.decision_details is not None
            assert row.decision_details["_truncated"] is True
            assert row.decision_details["size_bytes"] > 64 * 1024
            # Bounded columns never reject the row.
            assert row.status == "completed"
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_record_request_is_idempotent_on_request_id() -> None:
    engine, session_factory = await _build_sqlite_engine_and_factory()
    object_store = InMemoryObjectStore()
    service = RoutingRequestLogService(object_store=object_store, bucket=BUCKET)
    try:
        async with session_factory() as session:
            organization_id, router_id = await _bootstrap_org_and_router(session)
            first = await service.record_request(
                session,
                _payload(organization_id=organization_id, router_id=router_id),
            )
            replay = await service.record_request(
                session,
                _payload(organization_id=organization_id, router_id=router_id),
            )
            assert replay.id == first.id
            assert replay.created is False
            requests = (await session.execute(select(RoutingRequest))).scalars().all()
            assert len(requests) == 1
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_record_request_honors_current_router_zdr_over_snapshot() -> None:
    # A report carrying zdr=False for a router that toggled ZDR on after the
    # request resolved must still be persisted content-free.
    engine, session_factory = await _build_sqlite_engine_and_factory()
    object_store = InMemoryObjectStore()
    service = RoutingRequestLogService(object_store=object_store, bucket=BUCKET)
    try:
        async with session_factory() as session:
            organization_id, router_id = await _bootstrap_org_and_router(session)
            router = await session.get(ModelRouter, router_id)
            assert router is not None
            router.zdr = True
            await session.commit()

            result = await service.record_request(
                session,
                _payload(organization_id=organization_id, router_id=router_id),
            )
            assert result.created is True

            row = (await session.execute(select(RoutingRequest))).scalar_one()
            assert row.zdr is True
            assert row.blob_bucket is None
            assert row.request_blob_key is None
            assert row.error_message is None
            assert row.selector_reason is None
            for kind in BLOB_KINDS:
                stored = await object_store.get_object_metadata(
                    bucket=BUCKET,
                    object_key=f"routing/{organization_id}/{result.id}/{kind}.json",
                )
                assert stored is None
    finally:
        await engine.dispose()


def test_ingest_payload_requires_aware_received_at() -> None:
    # A naive received_at would silently skew the 5-minute prefix freshness
    # window, so the contract rejects it outright.
    payload = _payload(organization_id="org_x", router_id="rtr_x")
    data = payload.model_dump()
    data["received_at"] = datetime(2026, 6, 10, 12, 0, 0)  # noqa: DTZ001 - naive on purpose
    with pytest.raises(ValidationError):
        RoutingRequestIngestPayload.model_validate(data)


@pytest.mark.asyncio
async def test_record_request_concurrent_loser_deletes_its_blobs() -> None:
    engine, session_factory = await _build_sqlite_engine_and_factory()
    object_store = InMemoryObjectStore()
    service = RoutingRequestLogService(object_store=object_store, bucket=BUCKET)
    try:
        async with session_factory() as session:
            organization_id, router_id = await _bootstrap_org_and_router(session)
            winner = await service.record_request(
                session,
                _payload(organization_id=organization_id, router_id=router_id),
            )

            # Simulate the race: the duplicate pre-check misses because the
            # winner had not committed yet, so the loser writes blobs and only
            # collides at commit time on the unique request_id.
            real_lookup = service._existing_request_id
            lookups = {"count": 0}

            async def racy_lookup(session: AsyncSession, request_id: str) -> str | None:
                lookups["count"] += 1
                if lookups["count"] == 1:
                    return None
                return await real_lookup(session, request_id)

            service._existing_request_id = racy_lookup  # type: ignore[method-assign]

            deleted_keys: list[str] = []
            real_delete = object_store.delete_object

            async def tracking_delete(*, bucket: str, object_key: str) -> None:
                deleted_keys.append(object_key)
                await real_delete(bucket=bucket, object_key=object_key)

            object_store.delete_object = tracking_delete  # type: ignore[method-assign]

            loser = await service.record_request(
                session,
                _payload(organization_id=organization_id, router_id=router_id),
            )

            assert loser.created is False
            assert loser.id == winner.id
            requests = (await session.execute(select(RoutingRequest))).scalars().all()
            assert len(requests) == 1
            # The loser's four blobs were written under its own (discarded)
            # request pk and must all be cleaned up.
            assert len(deleted_keys) == len(BLOB_KINDS)
            for object_key in deleted_keys:
                assert winner.id not in object_key
                stored = await object_store.get_object_metadata(
                    bucket=BUCKET, object_key=object_key
                )
                assert stored is None
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_record_request_touches_and_cleans_prefix_entries() -> None:
    engine, session_factory = await _build_sqlite_engine_and_factory()
    object_store = InMemoryObjectStore()
    service = RoutingRequestLogService(
        object_store=object_store, bucket=BUCKET, cleanup_probability=1.0
    )
    try:
        async with session_factory() as session:
            organization_id, router_id = await _bootstrap_org_and_router(session)
            await service.record_request(
                session,
                _payload(
                    organization_id=organization_id,
                    router_id=router_id,
                    request_id="chatcmpl-turn-1",
                    prefix_hash=TOUCHED_HASH,
                ),
            )
            stale = datetime.now(tz=UTC) - timedelta(minutes=30)
            await session.execute(update(RoutingPrefixEntry).values(updated_at=stale))
            expired = datetime.now(tz=UTC) - timedelta(hours=2)
            session.add(
                RoutingPrefixEntry(
                    prefix_hash="c" * 64,
                    router_id=router_id,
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
            await session.commit()

            await service.record_request(
                session,
                _payload(
                    organization_id=organization_id,
                    router_id=router_id,
                    request_id="chatcmpl-turn-2",
                    touched_prefix_hash=TOUCHED_HASH,
                ),
            )

            entries = {
                entry.prefix_hash: entry
                for entry in (
                    (await session.execute(select(RoutingPrefixEntry))).scalars().all()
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
    finally:
        await engine.dispose()
