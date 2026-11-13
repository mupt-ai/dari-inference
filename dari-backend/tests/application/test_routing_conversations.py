from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool

from agent_host.application import (
    OrganizationNotFoundError,
    OrganizationPermissionError,
    OrganizationService,
    RoutingConversationFilters,
    RoutingConversationService,
)
from agent_host.application.routing import ModelRouterService
from agent_host.contracts import BootstrapUserRequest, CreateOrganizationApiKeyRequest
from agent_host.db import (
    ModelRouter,
    OrganizationMembership,
    RoutingRequest,
    RoutingToolSkillEvent,
    User,
    metadata,
)
from agent_host.domain import OrganizationRole
from agent_host.execution import InMemoryObjectStore, InsecureTestCredentialCipher

BUCKET = "conversation-payloads"
START = datetime(2026, 7, 20, 12, tzinfo=UTC)


class _UnexpectedInvitationEmailSender:
    async def send_organization_invitation(self, invitation: object) -> None:
        raise AssertionError("this test should not send invitation emails")


class ConversationEnv:
    def __init__(
        self,
        *,
        session: AsyncSession,
        service: RoutingConversationService,
        object_store: InMemoryObjectStore,
        organization_id: str,
        router_id: str,
        user_id: str,
        primary_key_id: str,
        secondary_key_id: str,
    ) -> None:
        self.session = session
        self.service = service
        self.object_store = object_store
        self.organization_id = organization_id
        self.router_id = router_id
        self.user_id = user_id
        self.primary_key_id = primary_key_id
        self.secondary_key_id = secondary_key_id


@pytest.fixture
async def conversation_env() -> AsyncIterator[ConversationEnv]:
    engine: AsyncEngine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
    )
    async with engine.begin() as connection:
        await connection.run_sync(metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    object_store = InMemoryObjectStore()
    organization_service = OrganizationService(
        invitation_email_sender=_UnexpectedInvitationEmailSender(),
    )
    router_service = ModelRouterService(
        cipher=InsecureTestCredentialCipher(),
        organization_service=organization_service,
        object_store=object_store,
    )
    async with session_factory() as session:
        owner = await organization_service.bootstrap_user(
            session,
            BootstrapUserRequest(
                supabase_user_id="sup_conversation_owner",
                email="owner@example.test",
                display_name="Conversation Owner",
            ),
        )
        organization_id = owner.organizations[0].id
        router = await router_service.create_router(
            session,
            organization_id,
            user_id=owner.user_id,
            name="Conversation Router",
            enabled_models=[
                "openai/gpt-5.6-sol",
                "anthropic/claude-fable-5",
            ],
            provider_keys={"openai": "sk-openai", "anthropic": "sk-anthropic"},
        )
        primary = await organization_service.create_api_key(
            session,
            organization_id,
            CreateOrganizationApiKeyRequest(
                label="Primary Key",
                key_type="routing",
            ),
            user_id=owner.user_id,
        )
        secondary = await organization_service.create_api_key(
            session,
            organization_id,
            CreateOrganizationApiKeyRequest(
                label="Secondary Key",
                key_type="routing",
            ),
            user_id=owner.user_id,
        )
        await session.commit()
        yield ConversationEnv(
            session=session,
            service=RoutingConversationService(object_store=object_store),
            object_store=object_store,
            organization_id=organization_id,
            router_id=router.id,
            user_id=owner.user_id,
            primary_key_id=primary.metadata.id,
            secondary_key_id=secondary.metadata.id,
        )
    await engine.dispose()


async def test_session_stream_filtering_happens_before_pagination(
    conversation_env: ConversationEnv,
) -> None:
    env = conversation_env
    records = []
    for index, (request_class, agent_id) in enumerate(
        [
            ("main", None),
            ("subagent", "a"),
            ("auxiliary", None),
            ("subagent", "b"),
            ("subagent", "a"),
            ("workflow", "w"),
            ("compaction", None),
            ("side_reply", None),
            ("unknown", None),
        ]
    ):
        record = _request(
            env,
            suffix=f"stream-{index}",
            at=START + timedelta(seconds=index),
            conversation_id=f"loop-{request_class}-{agent_id}",
            agent_session_id="root-session",
            api_key_id=env.primary_key_id,
        )
        record.request_metadata = {
            "agent_context": {
                "requestClass": request_class,
                "agentId": agent_id,
                "parentAgentId": "parent" if agent_id else None,
            }
        }
        records.append(record)
    env.session.add_all(records)
    await env.session.commit()
    detail = await env.service.get_conversation(
        env.session,
        env.organization_id,
        records[0].id,
        user_id=env.user_id,
        request_class="subagent",
        agent_id="a",
        limit=1,
    )
    assert detail.conversation.model_steps == 9
    assert detail.filtered_model_steps == 2
    assert len(detail.streams) == 8
    assert [step.id for step in detail.steps] == [records[4].id]
    assert detail.steps[0].agent_id == "a"
    assert detail.steps[0].request_class == "subagent"
    assert detail.has_more
    older = await env.service.get_conversation(
        env.session,
        env.organization_id,
        records[0].id,
        user_id=env.user_id,
        request_class="subagent",
        agent_id="a",
        limit=1,
        offset=1,
    )
    assert [step.id for step in older.steps] == [records[1].id]
    assert not older.has_more
    focused = await env.service.get_conversation(
        env.session, env.organization_id, records[0].id,
        user_id=env.user_id, focus_step_id=records[1].id, limit=1,
    )
    assert focused.focused_request_class == "subagent"
    assert focused.focused_agent_id == "a"
    assert focused.filtered_model_steps == 2
    assert [step.id for step in focused.steps] == [records[4].id]
    assert focused.has_more
    with pytest.raises(OrganizationNotFoundError):
        await env.service.get_conversation(
            env.session, env.organization_id, records[0].id,
            user_id=env.user_id, focus_step_id="outside-session",
        )
    empty = await env.service.get_conversation(
        env.session,
        env.organization_id,
        records[0].id,
        user_id=env.user_id,
        request_class="workflow",
        agent_id="nonexistent",
    )
    assert empty.filtered_model_steps == 0
    assert not empty.steps


def _request(
    env: ConversationEnv,
    *,
    suffix: str,
    at: datetime,
    conversation_id: str | None,
    api_key_id: str,
    agent_session_id: str | None = None,
    kind: str = "user_message",
    model: str | None = "openai/gpt-5.6-sol",
    provider: str | None = "openai",
    status: str = "completed",
    cost: str | None = "0.001",
    tokens: int | None = 100,
    zdr: bool = False,
    request_blob: bool = False,
    request_blob_format: str = "chat_projection_v1",
    response_blob: bool = False,
    source_protocol: str = "openai_chat",
    client_request_id: str | None = None,
    title: str | None = None,
    selector_output_blob: bool = False,
    message_count: int = 1,
    switched: bool = False,
    thinking_level: str | None = None,
) -> RoutingRequest:
    return RoutingRequest(
        id=f"rreq_{suffix}",
        organization_id=env.organization_id,
        router_id=env.router_id,
        api_key_id=api_key_id,
        attributed_user_id=env.user_id,
        request_id=f"request-{suffix}",
        client_request_id=client_request_id,
        source_protocol=source_protocol,
        request_kind=kind,
        conversation_id=conversation_id,
        agent_session_id=agent_session_id,
        conversation_title=title,
        stream=False,
        zdr=zdr,
        status=status,
        message_count=message_count,
        has_tools=kind == "tool_continuation",
        selected_model=model,
        model_switched=switched,
        selected_provider=provider,
        blob_bucket=(
            BUCKET if request_blob or response_blob or selector_output_blob else None
        ),
        request_blob_key=f"requests/{suffix}.json" if request_blob else None,
        request_blob_format=request_blob_format if request_blob else None,
        response_blob_key=f"responses/{suffix}.json" if response_blob else None,
        selector_output_blob_key=(
            f"selector-output/{suffix}.txt" if selector_output_blob else None
        ),
        selector_reason=(
            "Policy leased openai/gpt-5.6-sol/medium for 5 turns."
            if selector_output_blob
            else None
        ),
        decision_details=(
            {
                "decision_source": "selector",
                "strategy": "dari",
                "selected_reasoning_effort": "medium",
                "selector_lease_turns": 5,
            }
            if selector_output_blob
            else {"selected_reasoning_effort": thinking_level}
            if thinking_level is not None
            else None
        ),
        provider_input_tokens=tokens,
        provider_output_tokens=10 if tokens is not None else None,
        provider_total_tokens=(tokens + 10) if tokens is not None else None,
        provider_total_cost_usd=Decimal(cost) if cost is not None else None,
        provider_pricing_known=cost is not None,
        selector_latency_ms=5,
        provider_latency_ms=20,
        total_latency_ms=25,
        received_at=at,
        completed_at=at + timedelta(milliseconds=25),
    )


async def _seed_conversations(env: ConversationEnv) -> None:
    records = [
        _request(
            env,
            suffix="primary-first",
            at=START,
            conversation_id="shared-fingerprint",
            api_key_id=env.primary_key_id,
            title="Inspect Repository Files",
            request_blob=True,
            response_blob=True,
            selector_output_blob=True,
        ),
        _request(
            env,
            suffix="primary-tool",
            switched=True,
            at=START + timedelta(seconds=2),
            conversation_id="shared-fingerprint",
            api_key_id=env.primary_key_id,
            kind="tool_continuation",
            model="anthropic/claude-fable-5",
            provider="anthropic",
            cost="0.003",
            tokens=300,
            request_blob=True,
            response_blob=True,
            client_request_id="caller-primary-tool",
        ),
        _request(
            env,
            suffix="primary-final",
            switched=True,
            at=START + timedelta(seconds=4),
            conversation_id="shared-fingerprint",
            api_key_id=env.primary_key_id,
            model="openai/gpt-5.6-sol",
            provider="openai",
            status="provider_error",
            cost=None,
            tokens=None,
        ),
        # The same inferred conversation id on another key must be a distinct group.
        _request(
            env,
            suffix="secondary-collision",
            at=START + timedelta(minutes=1),
            conversation_id="shared-fingerprint",
            api_key_id=env.secondary_key_id,
            cost="0.010",
        ),
        # A missing conversation id is a one-row conversation keyed by request id.
        _request(
            env,
            suffix="primary-null-conversation",
            at=START + timedelta(minutes=2),
            conversation_id=None,
            api_key_id=env.primary_key_id,
            zdr=True,
            title="Private Conversation Title",
        ),
        _request(
            env,
            suffix="responses-excluded",
            at=START + timedelta(minutes=3),
            conversation_id="responses",
            api_key_id=env.primary_key_id,
            source_protocol="openai_responses",
        ),
    ]
    env.session.add_all(records)
    await env.object_store.write_object(
        bucket=BUCKET,
        object_key="selector-output/primary-first.txt",
        content_type="text/plain; charset=utf-8",
        payload=b'<think>cheap model suffices</think>{"selected_model":"openai/gpt-5.6-sol"}',
    )
    for suffix in ("primary-first", "primary-tool"):
        await env.object_store.write_object(
            bucket=BUCKET,
            object_key=f"requests/{suffix}.json",
            content_type="application/json",
            payload=f'{{"request":"{suffix}"}}'.encode(),
        )
        await env.object_store.write_object(
            bucket=BUCKET,
            object_key=f"responses/{suffix}.json",
            content_type="application/json",
            payload=f'{{"response":"{suffix}"}}'.encode(),
        )
    await env.session.commit()


@pytest.mark.asyncio
async def test_conversation_list_scopes_colliding_ids_and_computes_paths(
    conversation_env: ConversationEnv,
) -> None:
    await _seed_conversations(conversation_env)
    page = await conversation_env.service.list_conversations(
        conversation_env.session,
        conversation_env.organization_id,
        user_id=conversation_env.user_id,
        filters=RoutingConversationFilters(
            start=START - timedelta(minutes=1),
            end=START + timedelta(hours=1),
            user_id=conversation_env.user_id,
            sort_by="last_active",
            sort_direction="asc",
        ),
    )

    assert len(page.conversations) == 3
    first = page.conversations[0]
    assert first.conversation_ref == "rreq_primary-first"
    assert first.title == "Inspect Repository Files"
    assert first.api_key_id == conversation_env.primary_key_id
    assert first.messages_sent == 2
    assert first.model_steps == 3
    assert first.model_switches == 2
    assert first.model_path == (
        "openai/gpt-5.6-sol",
        "anthropic/claude-fable-5",
        "openai/gpt-5.6-sol",
    )
    assert first.provider_total_tokens == 420
    assert Decimal(first.provider_spend_usd or "0") == Decimal("0.004")
    assert first.priced_model_steps == 2
    assert first.unpriced_model_steps == 1
    assert first.has_error is True
    assert first.terminal_status == "provider_error"
    assert first.retention == "retained"

    collision = page.conversations[1]
    assert collision.conversation_id == "shared-fingerprint"
    assert collision.api_key_id == conversation_env.secondary_key_id
    assert collision.model_steps == 1

    null_conversation = page.conversations[2]
    assert null_conversation.conversation_id is None
    assert null_conversation.conversation_ref == "rreq_primary-null-conversation"
    # Stored titles serve as-is; the retention label reports the policy.
    assert null_conversation.title == "Private Conversation Title"
    assert null_conversation.retention == "zdr"
    assert page.conversation_count == 3
    assert page.model_switches == 2
    assert page.conversations_with_model_switches == 1


@pytest.mark.asyncio
async def test_agent_session_groups_compacted_context_runs(
    conversation_env: ConversationEnv,
) -> None:
    records = [
        _request(
            conversation_env,
            suffix="before-compaction",
            at=START,
            conversation_id="run-before",
            agent_session_id="session-stable",
            api_key_id=conversation_env.primary_key_id,
        ),
        _request(
            conversation_env,
            suffix="after-compaction",
            at=START + timedelta(minutes=1),
            conversation_id="run-after",
            agent_session_id="session-stable",
            api_key_id=conversation_env.primary_key_id,
            model="anthropic/claude-fable-5",
            provider="anthropic",
        ),
    ]
    conversation_env.session.add_all(records)
    await conversation_env.session.commit()

    page = await conversation_env.service.list_conversations(
        conversation_env.session,
        conversation_env.organization_id,
        user_id=conversation_env.user_id,
        filters=RoutingConversationFilters(
            start=START - timedelta(minutes=1),
            end=START + timedelta(minutes=2),
        ),
    )

    assert len(page.conversations) == 1
    summary = page.conversations[0]
    assert summary.agent_session_id == "session-stable"
    assert summary.context_runs == 2
    assert summary.model_steps == 2
    assert summary.model_path == (
        "openai/gpt-5.6-sol",
        "anthropic/claude-fable-5",
    )
    assert summary.model_switches == 0
    assert page.model_switches == 0
    assert page.conversations_with_model_switches == 0

    context_run_search = await conversation_env.service.list_conversations(
        conversation_env.session,
        conversation_env.organization_id,
        user_id=conversation_env.user_id,
        filters=RoutingConversationFilters(
            start=START - timedelta(minutes=1),
            end=START + timedelta(minutes=2),
            search="run-after",
        ),
    )
    assert [item.agent_session_id for item in context_run_search.conversations] == [
        "session-stable"
    ]

    detail = await conversation_env.service.get_conversation(
        conversation_env.session,
        conversation_env.organization_id,
        summary.conversation_ref,
        user_id=conversation_env.user_id,
    )

    assert [run.conversation_id for run in detail.context_runs] == [
        "run-before",
        "run-after",
    ]
    assert [run.model_path for run in detail.context_runs] == [
        ("openai/gpt-5.6-sol",),
        ("anthropic/claude-fable-5",),
    ]
    assert [step.conversation_id for step in detail.steps] == [
        "run-before",
        "run-after",
    ]


@pytest.mark.asyncio
async def test_conversation_detail_route_path_includes_thinking_levels(
    conversation_env: ConversationEnv,
) -> None:
    records = [
        _request(
            conversation_env,
            suffix=f"level-{index}",
            at=START + timedelta(seconds=index),
            conversation_id="level-run",
            api_key_id=conversation_env.primary_key_id,
            thinking_level=thinking_level,
        )
        for index, thinking_level in enumerate(("high", "low", "low", None))
    ]
    conversation_env.session.add_all(records)
    await conversation_env.session.commit()

    detail = await conversation_env.service.get_conversation(
        conversation_env.session,
        conversation_env.organization_id,
        records[0].id,
        user_id=conversation_env.user_id,
    )

    run = detail.context_runs[0]
    assert run.model_path == ("openai/gpt-5.6-sol",)
    assert [(route.model, route.thinking_level) for route in run.route_path] == [
        ("openai/gpt-5.6-sol", "high"),
        ("openai/gpt-5.6-sol", "low"),
        ("openai/gpt-5.6-sol", None),
    ]
    assert detail.streams[0].route_path == run.route_path


@pytest.mark.asyncio
async def test_conversations_are_grouped_and_resolved_within_source_protocol(
    conversation_env: ConversationEnv,
) -> None:
    records = [
        _request(
            conversation_env,
            suffix="protocol-chat",
            at=START,
            conversation_id="same-logical-id",
            api_key_id=conversation_env.primary_key_id,
            source_protocol="openai_chat",
            title="Chat Title",
        ),
        _request(
            conversation_env,
            suffix="protocol-responses-first",
            at=START + timedelta(seconds=1),
            conversation_id="same-logical-id",
            api_key_id=conversation_env.primary_key_id,
            source_protocol="openai_responses",
            title="Responses Conversation Title",
            request_blob=True,
            response_blob=True,
            message_count=7,
        ),
        _request(
            conversation_env,
            suffix="protocol-responses-tool",
            switched=True,
            at=START + timedelta(seconds=2),
            conversation_id="same-logical-id",
            api_key_id=conversation_env.primary_key_id,
            source_protocol="openai_responses",
            kind="tool_continuation",
            model="anthropic/claude-fable-5",
            provider="anthropic",
            request_blob=True,
            request_blob_format="interaction_request_v1",
            message_count=9,
        ),
        _request(
            conversation_env,
            suffix="protocol-anthropic",
            at=START + timedelta(seconds=3),
            conversation_id="same-logical-id",
            api_key_id=conversation_env.primary_key_id,
            source_protocol="anthropic_messages",
            title="Anthropic Conversation Title",
            message_count=4,
        ),
    ]
    conversation_env.session.add_all(records)
    await conversation_env.object_store.write_object(
        bucket=BUCKET,
        object_key="requests/protocol-responses-first.json",
        content_type="application/json",
        payload=b'{"messages":[{"role":"user","content":"normalized"}]}',
    )
    await conversation_env.object_store.write_object(
        bucket=BUCKET,
        object_key="responses/protocol-responses-first.json",
        content_type="application/json",
        payload=b'{"object":"response","output":[]}',
    )
    await conversation_env.object_store.write_object(
        bucket=BUCKET,
        object_key="requests/protocol-responses-tool.json",
        content_type="application/json",
        payload=(
            b'{"sourceProtocol":"openai_responses","items":['
            b'{"type":"tool_result","callId":"call_1","kind":"function",'
            b'"output":"result","outputShape":"string"}]}'
        ),
    )
    await conversation_env.session.commit()

    page = await conversation_env.service.list_conversations(
        conversation_env.session,
        conversation_env.organization_id,
        user_id=conversation_env.user_id,
        filters=RoutingConversationFilters(
            start=START - timedelta(minutes=1),
            end=START + timedelta(minutes=1),
            source_protocols=(
                "openai_chat",
                "openai_responses",
                "anthropic_messages",
            ),
            sort_by="last_active",
            sort_direction="asc",
        ),
    )

    assert page.conversation_count == 3
    assert [item.source_protocol for item in page.conversations] == [
        "openai_chat",
        "openai_responses",
        "anthropic_messages",
    ]
    chat, responses, anthropic = page.conversations
    assert chat.title == "Chat Title"
    assert responses.title == "Responses Conversation Title"
    assert responses.messages_sent == 1
    assert responses.model_steps == 2
    assert responses.model_switches == 1
    assert anthropic.title == "Anthropic Conversation Title"
    assert page.model_switches == 1

    detail = await conversation_env.service.get_conversation(
        conversation_env.session,
        conversation_env.organization_id,
        "rreq_protocol-responses-tool",
        user_id=conversation_env.user_id,
    )
    assert detail.conversation.source_protocol == "openai_responses"
    assert detail.conversation.title == "Responses Conversation Title"
    assert [step.id for step in detail.steps] == [
        "rreq_protocol-responses-first",
        "rreq_protocol-responses-tool",
    ]
    assert [step.message_count for step in detail.steps] == [7, 9]
    assert all(step.source_protocol == "openai_responses" for step in detail.steps)
    assert [step.client_request_format for step in detail.steps] == [
        "chat_projection_v1",
        "interaction_request_v1",
    ]
    assert all(
        step.client_response_format == "openai_responses" for step in detail.steps
    )

    legacy_request = await conversation_env.service.get_request_payload(
        conversation_env.session,
        conversation_env.organization_id,
        "rreq_protocol-responses-first",
        user_id=conversation_env.user_id,
        kind="client_request",
    )
    current_request = await conversation_env.service.get_request_payload(
        conversation_env.session,
        conversation_env.organization_id,
        "rreq_protocol-responses-tool",
        user_id=conversation_env.user_id,
        kind="client_request",
    )
    assert legacy_request.request_format == "chat_projection_v1"
    assert current_request.request_format == "interaction_request_v1"

    payload = await conversation_env.service.get_request_payload(
        conversation_env.session,
        conversation_env.organization_id,
        "rreq_protocol-responses-first",
        user_id=conversation_env.user_id,
        kind="client_response",
    )
    assert b"".join([chunk async for chunk in payload.chunks]) == (
        b'{"object":"response","output":[]}'
    )

    records[2].request_blob_format = "future_format_v2"
    await conversation_env.session.commit()
    with pytest.raises(RuntimeError, match="unsupported request blob format"):
        await conversation_env.service.get_request_payload(
            conversation_env.session,
            conversation_env.organization_id,
            records[2].id,
            user_id=conversation_env.user_id,
            kind="client_request",
        )

    # A retained blob whose format was never stamped (pre-format rollout
    # writers) must be rejected the same way, not silently defaulted.
    records[2].request_blob_format = None
    await conversation_env.session.commit()
    with pytest.raises(RuntimeError, match="unsupported request blob format"):
        await conversation_env.service.get_request_payload(
            conversation_env.session,
            conversation_env.organization_id,
            records[2].id,
            user_id=conversation_env.user_id,
            kind="client_request",
        )

    anthropic_only = await conversation_env.service.list_conversations(
        conversation_env.session,
        conversation_env.organization_id,
        user_id=conversation_env.user_id,
        filters=RoutingConversationFilters(
            start=START - timedelta(minutes=1),
            end=START + timedelta(minutes=1),
            source_protocols=("anthropic_messages",),
        ),
    )
    assert anthropic_only.conversation_count == 1
    assert anthropic_only.conversations[0].source_protocol == "anthropic_messages"

    anthropic_detail = await conversation_env.service.get_conversation(
        conversation_env.session,
        conversation_env.organization_id,
        "rreq_protocol-anthropic",
        user_id=conversation_env.user_id,
    )
    assert anthropic_detail.conversation.retention == "retained"
    assert anthropic_detail.conversation.title == "Anthropic Conversation Title"
    assert [step.id for step in anthropic_detail.steps] == ["rreq_protocol-anthropic"]
    assert anthropic_detail.steps[0].source_protocol == "anthropic_messages"
    assert anthropic_detail.steps[0].client_response_format == "anthropic_messages"
    assert anthropic_detail.steps[0].client_request_available is False
    assert anthropic_detail.steps[0].client_response_available is False


@pytest.mark.asyncio
async def test_conversation_detail_rejects_unrecognized_source_protocol(
    conversation_env: ConversationEnv,
) -> None:
    record = _request(
        conversation_env,
        suffix="future-protocol",
        at=START,
        conversation_id="future-conversation",
        api_key_id=conversation_env.primary_key_id,
    )
    record.source_protocol = None
    conversation_env.session.add(record)
    await conversation_env.session.commit()

    with pytest.raises(OrganizationNotFoundError, match="Unknown routing conversation"):
        await conversation_env.service.get_conversation(
            conversation_env.session,
            conversation_env.organization_id,
            record.id,
            user_id=conversation_env.user_id,
        )
    with pytest.raises(OrganizationNotFoundError, match="Unknown routing request"):
        await conversation_env.service.get_request_payload(
            conversation_env.session,
            conversation_env.organization_id,
            record.id,
            user_id=conversation_env.user_id,
            kind="client_request",
        )


@pytest.mark.asyncio
async def test_conversation_detail_resolves_gateway_request_id(
    conversation_env: ConversationEnv,
) -> None:
    record = _request(
        conversation_env,
        suffix="status-link",
        at=START,
        conversation_id="status-link-conversation",
        api_key_id=conversation_env.primary_key_id,
    )
    conversation_env.session.add(record)
    await conversation_env.session.commit()

    detail = await conversation_env.service.get_conversation(
        conversation_env.session,
        conversation_env.organization_id,
        "request-status-link",
        user_id=conversation_env.user_id,
    )

    assert [step.id for step in detail.steps] == [record.id]


@pytest.mark.asyncio
async def test_conversation_list_filters_by_api_key_and_paginates(
    conversation_env: ConversationEnv,
) -> None:
    await _seed_conversations(conversation_env)
    page = await conversation_env.service.list_conversations(
        conversation_env.session,
        conversation_env.organization_id,
        user_id=conversation_env.user_id,
        filters=RoutingConversationFilters(
            start=START - timedelta(minutes=1),
            end=START + timedelta(hours=1),
            api_key_id=conversation_env.primary_key_id,
            sort_by="model_steps",
            sort_direction="desc",
            limit=1,
        ),
    )

    assert [item.model_steps for item in page.conversations] == [3]
    assert page.next_offset == 1


@pytest.mark.asyncio
async def test_conversation_list_returns_totals_past_last_page(
    conversation_env: ConversationEnv,
) -> None:
    await _seed_conversations(conversation_env)
    page = await conversation_env.service.list_conversations(
        conversation_env.session,
        conversation_env.organization_id,
        user_id=conversation_env.user_id,
        filters=RoutingConversationFilters(
            start=START - timedelta(minutes=1),
            end=START + timedelta(hours=1),
            limit=1,
            offset=100,
        ),
    )

    assert page.conversations == ()
    assert page.conversation_count == 3
    assert page.model_switches == 2
    assert page.conversations_with_model_switches == 1
    assert page.next_offset is None


@pytest.mark.asyncio
async def test_conversation_list_uses_only_projected_summary_columns(
    conversation_env: ConversationEnv,
) -> None:
    await _seed_conversations(conversation_env)
    conversation_env.session.expunge_all()

    page = await conversation_env.service.list_conversations(
        conversation_env.session,
        conversation_env.organization_id,
        user_id=conversation_env.user_id,
        filters=RoutingConversationFilters(
            start=START - timedelta(minutes=1),
            end=START + timedelta(hours=1),
        ),
    )

    assert page.conversation_count == 3
    assert page.conversations[0].model_steps == 1
    assert page.conversations[-1].model_steps == 3


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("search", "expected_count"),
    [
        ("Secondary Key", 1),
        ("conversation router", 3),
        ("OWNER@EXAMPLE.TEST", 3),
        ("shared-fingerprint", 2),
        ("request-primary-tool", 1),
        ("caller-primary-tool", 1),
    ],
)
async def test_conversation_search_filters_complete_result_set_before_pagination(
    conversation_env: ConversationEnv,
    search: str,
    expected_count: int,
) -> None:
    await _seed_conversations(conversation_env)
    page = await conversation_env.service.list_conversations(
        conversation_env.session,
        conversation_env.organization_id,
        user_id=conversation_env.user_id,
        filters=RoutingConversationFilters(
            start=START - timedelta(minutes=1),
            end=START + timedelta(hours=1),
            search=search,
            limit=1,
        ),
    )

    assert page.conversation_count == expected_count
    assert len(page.conversations) == 1
    assert page.next_offset == (1 if expected_count > 1 else None)
    if search == "Secondary Key":
        assert page.conversations[0].api_key_id == conversation_env.secondary_key_id
    if search in {"request-primary-tool", "caller-primary-tool"}:
        assert page.conversations[0].model_steps == 3


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "source_protocol",
    ["openai_chat", "openai_responses", "anthropic_messages"],
)
async def test_conversation_search_matches_latest_title_outside_date_window(
    conversation_env: ConversationEnv,
    source_protocol: str,
) -> None:
    suffix = source_protocol.replace("_", "-")
    conversation_env.session.add_all(
        [
            _request(
                conversation_env,
                suffix=f"{suffix}-title-before-window",
                at=START - timedelta(days=1),
                conversation_id="titled-conversation",
                api_key_id=conversation_env.primary_key_id,
                source_protocol=source_protocol,
                title="Review Authentication Edge Cases",
            ),
            _request(
                conversation_env,
                suffix=f"{suffix}-title-inside-window",
                at=START,
                conversation_id="titled-conversation",
                api_key_id=conversation_env.primary_key_id,
                source_protocol=source_protocol,
            ),
        ]
    )
    await conversation_env.session.commit()

    page = await conversation_env.service.list_conversations(
        conversation_env.session,
        conversation_env.organization_id,
        user_id=conversation_env.user_id,
        filters=RoutingConversationFilters(
            start=START - timedelta(minutes=1),
            end=START + timedelta(minutes=1),
            source_protocols=(source_protocol,),
            search="authentication edge",
        ),
    )

    assert page.conversation_count == 1
    assert [item.title for item in page.conversations] == [
        "Review Authentication Edge Cases"
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("source_protocol", "title"),
    [
        ("openai_responses", "Responses Activity Title"),
        ("anthropic_messages", "Anthropic Activity Title"),
    ],
)
async def test_conversation_search_matches_non_chat_titles(
    conversation_env: ConversationEnv,
    source_protocol: str,
    title: str,
) -> None:
    suffix = source_protocol.replace("_", "-")
    conversation_env.session.add(
        _request(
            conversation_env,
            suffix=f"{suffix}-title",
            at=START,
            conversation_id=f"{source_protocol}-title",
            api_key_id=conversation_env.primary_key_id,
            source_protocol=source_protocol,
            title=title,
        )
    )
    await conversation_env.session.commit()

    page = await conversation_env.service.list_conversations(
        conversation_env.session,
        conversation_env.organization_id,
        user_id=conversation_env.user_id,
        filters=RoutingConversationFilters(
            start=START - timedelta(minutes=1),
            end=START + timedelta(minutes=1),
            source_protocols=(source_protocol,),
            search="activity title",
        ),
    )

    assert page.conversation_count == 1
    assert [item.title for item in page.conversations] == [title]


@pytest.mark.asyncio
async def test_blank_conversation_id_uses_request_fallback_consistently(
    conversation_env: ConversationEnv,
) -> None:
    conversation_env.session.add(
        _request(
            conversation_env,
            suffix="blank-conversation",
            at=START,
            conversation_id="",
            api_key_id=conversation_env.primary_key_id,
        )
    )
    await conversation_env.session.commit()

    page = await conversation_env.service.list_conversations(
        conversation_env.session,
        conversation_env.organization_id,
        user_id=conversation_env.user_id,
        filters=RoutingConversationFilters(
            start=START - timedelta(minutes=1),
            end=START + timedelta(minutes=1),
        ),
    )

    assert page.conversation_count == 1
    assert len(page.conversations) == 1
    assert page.conversations[0].conversation_ref == "rreq_blank-conversation"
    assert page.conversations[0].conversation_id is None


@pytest.mark.asyncio
async def test_conversation_search_normalizes_whitespace_and_matches_key_prefix(
    conversation_env: ConversationEnv,
) -> None:
    await _seed_conversations(conversation_env)
    page = await conversation_env.service.list_conversations(
        conversation_env.session,
        conversation_env.organization_id,
        user_id=conversation_env.user_id,
        filters=RoutingConversationFilters(
            start=START - timedelta(minutes=1),
            end=START + timedelta(hours=1),
            search=f"  {conversation_env.primary_key_id}  ",
        ),
    )

    assert page.conversation_count == 2
    assert {item.api_key_id for item in page.conversations} == {
        conversation_env.primary_key_id
    }


@pytest.mark.asyncio
async def test_conversation_list_applies_shared_activity_dimensions(
    conversation_env: ConversationEnv,
) -> None:
    await _seed_conversations(conversation_env)
    page = await conversation_env.service.list_conversations(
        conversation_env.session,
        conversation_env.organization_id,
        user_id=conversation_env.user_id,
        filters=RoutingConversationFilters(
            start=START - timedelta(minutes=1),
            end=START + timedelta(hours=1),
            router_id=conversation_env.router_id,
            api_key_ids=(conversation_env.primary_key_id,),
            models=("anthropic/claude-fable-5",),
            provider="anthropic",
            status="completed",
        ),
    )

    assert page.conversation_count == 1
    # The switch is a property of the step, stamped at ingest, so a model
    # filter that keeps only the switched-to step still reports it, and the
    # row shows the same number as the header it sits under.
    assert page.model_switches == 1
    assert len(page.conversations) == 1
    assert page.conversations[0].model_switches == page.model_switches
    conversation = page.conversations[0]
    assert conversation.conversation_ref == "rreq_primary-tool"
    assert conversation.api_key_id == conversation_env.primary_key_id
    assert conversation.model_steps == 1
    assert conversation.model_path == ("anthropic/claude-fable-5",)
    assert conversation.provider_path == ("anthropic",)
    assert conversation.provider_total_tokens == 310


@pytest.mark.asyncio
async def test_conversation_identity_filter_unions_people_and_keys(
    conversation_env: ConversationEnv,
) -> None:
    await _seed_conversations(conversation_env)
    page = await conversation_env.service.list_conversations(
        conversation_env.session,
        conversation_env.organization_id,
        user_id=conversation_env.user_id,
        filters=RoutingConversationFilters(
            start=START - timedelta(minutes=1),
            end=START + timedelta(hours=1),
            api_key_ids=(conversation_env.secondary_key_id,),
            user_ids=(conversation_env.user_id,),
        ),
    )

    assert page.conversation_count == 3
    assert {item.api_key_id for item in page.conversations} == {
        conversation_env.primary_key_id,
        conversation_env.secondary_key_id,
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("sort_by", "sort_direction", "expected_ref"),
    [
        ("last_active", "asc", "rreq_primary-first"),
        ("last_active", "desc", "rreq_primary-null-conversation"),
        ("messages", "desc", "rreq_primary-first"),
        ("model_steps", "desc", "rreq_primary-first"),
        ("model_switches", "desc", "rreq_primary-first"),
        ("model_switches", "asc", "rreq_primary-null-conversation"),
        ("spend", "desc", "rreq_secondary-collision"),
        ("tokens", "desc", "rreq_primary-first"),
    ],
)
async def test_conversation_list_sorts_complete_groups_before_pagination(
    conversation_env: ConversationEnv,
    sort_by: str,
    sort_direction: str,
    expected_ref: str,
) -> None:
    await _seed_conversations(conversation_env)
    page = await conversation_env.service.list_conversations(
        conversation_env.session,
        conversation_env.organization_id,
        user_id=conversation_env.user_id,
        filters=RoutingConversationFilters(
            start=START - timedelta(minutes=1),
            end=START + timedelta(hours=1),
            sort_by=sort_by,
            sort_direction=sort_direction,
            limit=1,
        ),
    )

    assert page.conversations[0].conversation_ref == expected_ref


@pytest.mark.asyncio
async def test_conversation_summary_distinguishes_recovered_and_terminal_errors(
    conversation_env: ConversationEnv,
) -> None:
    conversation_env.session.add_all(
        [
            _request(
                conversation_env,
                suffix="recovered-error",
                at=START,
                conversation_id="recovered",
                api_key_id=conversation_env.primary_key_id,
                status="provider_error",
                cost=None,
                tokens=None,
            ),
            _request(
                conversation_env,
                suffix="recovered-final",
                at=START + timedelta(seconds=1),
                conversation_id="recovered",
                api_key_id=conversation_env.primary_key_id,
            ),
        ]
    )
    await conversation_env.session.commit()

    page = await conversation_env.service.list_conversations(
        conversation_env.session,
        conversation_env.organization_id,
        user_id=conversation_env.user_id,
        filters=RoutingConversationFilters(
            start=START - timedelta(minutes=1),
            end=START + timedelta(hours=1),
        ),
    )

    summary = page.conversations[0]
    assert summary.has_error is True
    assert summary.terminal_status == "completed"


@pytest.mark.asyncio
async def test_conversation_list_metrics_match_the_selected_date_range(
    conversation_env: ConversationEnv,
) -> None:
    conversation_env.session.add_all(
        [
            _request(
                conversation_env,
                suffix="before-window",
                at=START - timedelta(hours=2),
                conversation_id="cross-window",
                api_key_id=conversation_env.primary_key_id,
                cost="0.900",
                tokens=900,
                title="Cross Window Conversation",
            ),
            _request(
                conversation_env,
                suffix="inside-window",
                at=START,
                conversation_id="cross-window",
                api_key_id=conversation_env.primary_key_id,
                cost="0.001",
                tokens=100,
            ),
        ]
    )
    await conversation_env.session.commit()

    page = await conversation_env.service.list_conversations(
        conversation_env.session,
        conversation_env.organization_id,
        user_id=conversation_env.user_id,
        filters=RoutingConversationFilters(
            start=START - timedelta(minutes=1),
            end=START + timedelta(hours=1),
        ),
    )

    summary = page.conversations[0]
    assert summary.conversation_ref == "rreq_inside-window"
    assert summary.title == "Cross Window Conversation"
    assert summary.messages_sent == 1
    assert summary.model_steps == 1
    assert summary.provider_total_tokens == 110
    assert Decimal(summary.provider_spend_usd or "0") == Decimal("0.001")

    detail = await conversation_env.service.get_conversation(
        conversation_env.session,
        conversation_env.organization_id,
        summary.conversation_ref,
        user_id=conversation_env.user_id,
    )
    assert [step.id for step in detail.steps] == [
        "rreq_before-window",
        "rreq_inside-window",
    ]
    assert detail.conversation.title == "Cross Window Conversation"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "source_protocol",
    ["openai_chat", "openai_responses", "anthropic_messages"],
)
async def test_regenerated_conversation_title_overrides_the_first_turn_title(
    conversation_env: ConversationEnv,
    source_protocol: str,
) -> None:
    """A later re-run of the title classifier wins over the first-turn title.

    The routing backend re-runs the title classifier on the 10th user turn and
    ingests it on that turn's request row. The activity view must surface the
    latest generated title for the conversation, not the stale first-turn one.
    """
    suffix = source_protocol.replace("_", "-")
    conversation_env.session.add_all(
        [
            _request(
                conversation_env,
                suffix=f"{suffix}-turn-1",
                at=START,
                conversation_id="regenerated-title",
                api_key_id=conversation_env.primary_key_id,
                source_protocol=source_protocol,
                title="Initial Vague Title",
            ),
            _request(
                conversation_env,
                suffix=f"{suffix}-turn-10",
                at=START + timedelta(minutes=10),
                conversation_id="regenerated-title",
                api_key_id=conversation_env.primary_key_id,
                source_protocol=source_protocol,
                title="Review Authentication Edge Cases",
            ),
        ]
    )
    await conversation_env.session.commit()

    page = await conversation_env.service.list_conversations(
        conversation_env.session,
        conversation_env.organization_id,
        user_id=conversation_env.user_id,
        filters=RoutingConversationFilters(
            start=START - timedelta(minutes=1),
            end=START + timedelta(hours=1),
            source_protocols=(source_protocol,),
        ),
    )

    summary = page.conversations[0]
    assert summary.title == "Review Authentication Edge Cases"

    detail = await conversation_env.service.get_conversation(
        conversation_env.session,
        conversation_env.organization_id,
        summary.conversation_ref,
        user_id=conversation_env.user_id,
    )
    assert detail.conversation.title == "Review Authentication Edge Cases"

    stale_search = await conversation_env.service.list_conversations(
        conversation_env.session,
        conversation_env.organization_id,
        user_id=conversation_env.user_id,
        filters=RoutingConversationFilters(
            start=START - timedelta(minutes=1),
            end=START + timedelta(hours=1),
            source_protocols=(source_protocol,),
            search="initial vague",
        ),
    )
    current_search = await conversation_env.service.list_conversations(
        conversation_env.session,
        conversation_env.organization_id,
        user_id=conversation_env.user_id,
        filters=RoutingConversationFilters(
            start=START - timedelta(minutes=1),
            end=START + timedelta(hours=1),
            source_protocols=(source_protocol,),
            search="authentication edge",
        ),
    )
    assert stale_search.conversation_count == 0
    assert current_search.conversation_count == 1


@pytest.mark.asyncio
async def test_conversation_detail_and_payloads_are_lazy_and_policy_gated(
    conversation_env: ConversationEnv,
) -> None:
    await _seed_conversations(conversation_env)
    detail = await conversation_env.service.get_conversation(
        conversation_env.session,
        conversation_env.organization_id,
        "rreq_primary-first",
        user_id=conversation_env.user_id,
    )

    assert [step.id for step in detail.steps] == [
        "rreq_primary-first",
        "rreq_primary-tool",
        "rreq_primary-final",
    ]
    assert detail.steps[0].client_request_available is True
    assert detail.steps[0].client_response_available is True
    assert detail.steps[2].client_response_available is False
    # The fixture stamps a plain strategy marker: a live selector grant.
    assert detail.steps[0].decision_source == "selector"
    assert detail.steps[0].selected_reasoning_effort == "medium"
    assert detail.steps[0].selector_selected_model == "openai/gpt-5.6-sol"
    assert detail.steps[0].selector_selected_reasoning_effort == "medium"
    assert detail.steps[0].selector_lease_turns == 5
    assert detail.steps[1].selected_reasoning_effort is None
    assert detail.steps[0].selector_reason is not None
    assert detail.steps[0].selector_output_available is True

    selector_output = await conversation_env.service.get_request_payload(
        conversation_env.session,
        conversation_env.organization_id,
        "rreq_primary-first",
        user_id=conversation_env.user_id,
        kind="selector_output",
    )
    assert selector_output.content_type == "text/plain; charset=utf-8"
    assert b"selected_model" in b"".join(
        [chunk async for chunk in selector_output.chunks]
    )
    payload = await conversation_env.service.get_request_payload(
        conversation_env.session,
        conversation_env.organization_id,
        "rreq_primary-first",
        user_id=conversation_env.user_id,
        kind="client_response",
    )
    assert b"".join([chunk async for chunk in payload.chunks]) == (
        b'{"response":"primary-first"}'
    )

    router = await conversation_env.session.get(ModelRouter, conversation_env.router_id)
    assert router is not None
    router.zdr = True
    await conversation_env.session.commit()
    hidden_detail = await conversation_env.service.get_conversation(
        conversation_env.session,
        conversation_env.organization_id,
        "rreq_primary-first",
        user_id=conversation_env.user_id,
    )
    # ZDR is enforced at write time; content stored before the toggle keeps
    # serving. The retention label still reports the router's current policy.
    assert hidden_detail.conversation.retention == "zdr"
    assert hidden_detail.conversation.title == "Inspect Repository Files"
    assert hidden_detail.steps[0].selector_reason is not None
    assert hidden_detail.steps[0].selector_output_available is True
    replay = await conversation_env.service.get_request_payload(
        conversation_env.session,
        conversation_env.organization_id,
        "rreq_primary-first",
        user_id=conversation_env.user_id,
        kind="client_request",
    )
    assert b"".join([chunk async for chunk in replay.chunks]) == (
        b'{"request":"primary-first"}'
    )


@pytest.mark.asyncio
async def test_conversation_detail_identifies_single_candidate_policy_bypasses(
    conversation_env: ConversationEnv,
) -> None:
    await _seed_conversations(conversation_env)
    record = await conversation_env.session.get(RoutingRequest, "rreq_primary-first")
    assert record is not None
    record.decision_details = {
        **(record.decision_details or {}),
        "selector_policy_bypass": "single_candidate",
    }
    await conversation_env.session.commit()

    detail = await conversation_env.service.get_conversation(
        conversation_env.session,
        conversation_env.organization_id,
        "rreq_primary-first",
        user_id=conversation_env.user_id,
    )
    assert detail.steps[0].selector_policy_bypassed is True
    assert detail.steps[0].selector_output_available is False

    # Existing rows are recognized from the selector's stable legacy reason.
    record.decision_details = {
        key: value
        for key, value in (record.decision_details or {}).items()
        if key != "selector_policy_bypass"
    }
    record.selector_reason = (
        "The router has only one compatible model/thinking-level pair."
    )
    await conversation_env.session.commit()
    legacy_detail = await conversation_env.service.get_conversation(
        conversation_env.session,
        conversation_env.organization_id,
        "rreq_primary-first",
        user_id=conversation_env.user_id,
    )
    assert legacy_detail.steps[0].selector_policy_bypassed is True
    assert legacy_detail.steps[0].selector_output_available is False


@pytest.mark.asyncio
async def test_conversation_detail_includes_normalized_skill_activity(
    conversation_env: ConversationEnv,
) -> None:
    request = _request(
        conversation_env,
        suffix="pi-skill-step",
        at=START,
        conversation_id="pi-skill-conversation",
        api_key_id=conversation_env.primary_key_id,
    )
    conversation_env.session.add(request)
    conversation_env.session.add_all(
        [
            RoutingToolSkillEvent(
                id="rtse_pi_skill_use",
                routing_request_id=request.id,
                event_type="skill_use",
                capability_id="unattributed:name:thermo-nuclear-code-quality-review",
                observed_name="thermo-nuclear-code-quality-review",
                skill_version=None,
                evidence_source="skill_command_expansion",
                ordinal=0,
            ),
            RoutingToolSkillEvent(
                id="rtse_pi_skill_read",
                routing_request_id=request.id,
                event_type="skill_load",
                capability_id="unattributed:name:thermo-nuclear-code-quality-review",
                observed_name="thermo-nuclear-code-quality-review",
                skill_version="2",
                evidence_source="skill_file_read",
                ordinal=1,
            ),
            RoutingToolSkillEvent(
                id="rtse_pi_read_tool",
                routing_request_id=request.id,
                event_type="tool_call",
                capability_id="read",
                observed_name="read",
                skill_version=None,
                evidence_source="model_tool_call",
                ordinal=2,
            ),
        ]
    )
    await conversation_env.session.commit()

    detail = await conversation_env.service.get_conversation(
        conversation_env.session,
        conversation_env.organization_id,
        request.id,
        user_id=conversation_env.user_id,
    )

    assert [event.event_type for event in detail.steps[0].skill_events] == [
        "skill_use",
        "skill_load",
    ]
    assert [event.observed_name for event in detail.steps[0].skill_events] == [
        "thermo-nuclear-code-quality-review",
        "thermo-nuclear-code-quality-review",
    ]
    assert detail.steps[0].skill_events[1].skill_version == "2"


@pytest.mark.asyncio
async def test_conversation_detail_paginates_from_newest_and_summarizes_complete_thread(
    conversation_env: ConversationEnv,
) -> None:
    records = [
        _request(
            conversation_env,
            suffix=f"long-{index:03d}",
            at=START + timedelta(milliseconds=index),
            conversation_id="long-conversation",
            api_key_id=conversation_env.primary_key_id,
        )
        for index in range(500)
    ]
    records.append(
        _request(
            conversation_env,
            suffix="long-final",
            switched=True,
            at=START + timedelta(milliseconds=500),
            conversation_id="long-conversation",
            api_key_id=conversation_env.primary_key_id,
            model="anthropic/claude-fable-5",
            provider="anthropic",
            status="aborted",
            cost="0.002",
            tokens=200,
        )
    )
    conversation_env.session.add_all(records)
    await conversation_env.session.commit()

    # Default page is the newest 25 steps; the page stays chronological so its
    # last step is the most recent turn.
    first_page = await conversation_env.service.get_conversation(
        conversation_env.session,
        conversation_env.organization_id,
        "rreq_long-000",
        user_id=conversation_env.user_id,
    )

    assert first_page.limit == 25
    assert first_page.offset == 0
    assert first_page.has_more is True
    assert first_page.next_offset == 25
    assert len(first_page.steps) == 25
    assert first_page.steps[0].id == "rreq_long-476"
    assert first_page.steps[-1].id == "rreq_long-final"
    # The summary still describes the complete 501-step thread.
    assert first_page.conversation.messages_sent == 501
    assert first_page.conversation.model_steps == 501
    assert first_page.conversation.model_switches == 1
    assert first_page.conversation.model_path == (
        "openai/gpt-5.6-sol",
        "anthropic/claude-fable-5",
    )
    assert first_page.conversation.provider_total_tokens == 55_210
    assert first_page.conversation.provider_spend_usd == "0.502"
    assert first_page.conversation.has_aborted is True
    assert first_page.conversation.terminal_status == "aborted"
    assert first_page.conversation.last_at == START + timedelta(milliseconds=500)

    # The next older page continues from the cursor and is strictly older.
    second_page = await conversation_env.service.get_conversation(
        conversation_env.session,
        conversation_env.organization_id,
        "rreq_long-000",
        user_id=conversation_env.user_id,
        offset=25,
    )
    assert second_page.offset == 25
    assert second_page.has_more is True
    assert second_page.next_offset == 50
    assert len(second_page.steps) == 25
    assert second_page.steps[0].id == "rreq_long-451"
    assert second_page.steps[-1].id == "rreq_long-475"

    # The oldest page trims to the start of the conversation and ends paging.
    final_page = await conversation_env.service.get_conversation(
        conversation_env.session,
        conversation_env.organization_id,
        "rreq_long-000",
        user_id=conversation_env.user_id,
        offset=500,
    )
    assert final_page.has_more is False
    assert final_page.next_offset is None
    assert [step.id for step in final_page.steps] == [
        f"rreq_long-{index:03d}" for index in range(0, 1)
    ]

    # Walking every page covers the whole conversation with no gaps or overlaps.
    seen: list[str] = []
    offset = 0
    while True:
        page = await conversation_env.service.get_conversation(
            conversation_env.session,
            conversation_env.organization_id,
            "rreq_long-000",
            user_id=conversation_env.user_id,
            offset=offset,
        )
        seen.extend(step.id for step in page.steps)
        if not page.has_more:
            break
        offset = page.next_offset
    # Walking every page covers the whole conversation with no gaps or overlaps.
    # Pages arrive newest-first, so compare as a sorted set rather than order.
    expected = [f"rreq_long-{index:03d}" for index in range(500)] + ["rreq_long-final"]
    assert sorted(seen) == sorted(expected)
    assert len(seen) == 501


@pytest.mark.asyncio
async def test_conversation_detail_rejects_invalid_pagination(
    conversation_env: ConversationEnv,
) -> None:
    await _seed_conversations(conversation_env)
    with pytest.raises(ValueError, match="limit must be between"):
        await conversation_env.service.get_conversation(
            conversation_env.session,
            conversation_env.organization_id,
            "rreq_primary-first",
            user_id=conversation_env.user_id,
            limit=0,
        )
    with pytest.raises(ValueError, match="limit must be between"):
        await conversation_env.service.get_conversation(
            conversation_env.session,
            conversation_env.organization_id,
            "rreq_primary-first",
            user_id=conversation_env.user_id,
            limit=101,
        )
    with pytest.raises(ValueError, match="offset must be non-negative"):
        await conversation_env.service.get_conversation(
            conversation_env.session,
            conversation_env.organization_id,
            "rreq_primary-first",
            user_id=conversation_env.user_id,
            offset=-1,
        )


@pytest.mark.asyncio
async def test_conversation_detail_offset_past_end_returns_empty_page(
    conversation_env: ConversationEnv,
) -> None:
    await _seed_conversations(conversation_env)
    page = await conversation_env.service.get_conversation(
        conversation_env.session,
        conversation_env.organization_id,
        "rreq_primary-first",
        user_id=conversation_env.user_id,
        offset=1000,
    )
    assert page.steps == ()
    assert page.has_more is False
    assert page.next_offset is None
    assert page.conversation.model_steps == 3


@pytest.mark.asyncio
async def test_conversation_filters_allow_org_scope_and_reject_two_identities(
    conversation_env: ConversationEnv,
) -> None:
    await _seed_conversations(conversation_env)
    page = await conversation_env.service.list_conversations(
        conversation_env.session,
        conversation_env.organization_id,
        user_id=conversation_env.user_id,
        filters=RoutingConversationFilters(
            start=START - timedelta(minutes=1),
            end=START + timedelta(hours=1),
        ),
    )
    assert page.conversation_count == 3

    with pytest.raises(ValueError, match="at most one"):
        await conversation_env.service.list_conversations(
            conversation_env.session,
            conversation_env.organization_id,
            user_id=conversation_env.user_id,
            filters=RoutingConversationFilters(
                start=START,
                end=START + timedelta(hours=1),
                user_id=conversation_env.user_id,
                api_key_id=conversation_env.primary_key_id,
            ),
        )


@pytest.mark.asyncio
async def test_own_only_reads_see_just_the_callers_conversations(
    conversation_env: ConversationEnv,
) -> None:
    """A dreamer key reads its user's conversations, even as a plain member,
    and nothing a teammate routed."""
    env = conversation_env
    env.session.add(
        User(id="usr_member", supabase_user_id="sup_member", email="member@example.test")
    )
    env.session.add(
        OrganizationMembership(
            organization_id=env.organization_id,
            user_id="usr_member",
            role=OrganizationRole.MEMBER,
        )
    )
    mine = _request(
        env, suffix="mine", at=START, conversation_id="mine", api_key_id=env.primary_key_id,
        response_blob=True,
    )
    mine.attributed_user_id = "usr_member"
    theirs = _request(
        env, suffix="theirs", at=START, conversation_id="theirs", api_key_id=env.secondary_key_id,
        response_blob=True,
    )
    env.session.add_all([mine, theirs])
    await env.session.commit()
    window = RoutingConversationFilters(start=START - timedelta(hours=1), end=START + timedelta(hours=1))

    def read(**kwargs):  # noqa: ANN003, ANN202
        return {"user_id": "usr_member", "own_only": True, **kwargs}

    page = await env.service.list_conversations(env.session, env.organization_id, filters=window, **read())
    assert [summary.conversation_id for summary in page.conversations] == ["mine"]
    # A key filter is OR'd with the user filter, so it must not widen the read.
    widened = replace(window, api_key_ids=(env.secondary_key_id,))
    page = await env.service.list_conversations(env.session, env.organization_id, filters=widened, **read())
    assert [summary.conversation_id for summary in page.conversations] == ["mine"]

    detail = await env.service.get_conversation(env.session, env.organization_id, "rreq_mine", **read())
    assert [step.id for step in detail.steps] == ["rreq_mine"]
    with pytest.raises(OrganizationNotFoundError):
        await env.service.get_conversation(env.session, env.organization_id, "rreq_theirs", **read())
    with pytest.raises(OrganizationNotFoundError):
        await env.service.get_request_payload(
            env.session, env.organization_id, "rreq_theirs", kind="client_response", **read()
        )
    # Without own_only the member is not an admin and reads nothing.
    with pytest.raises(OrganizationPermissionError):
        await env.service.list_conversations(
            env.session, env.organization_id, filters=window, user_id="usr_member"
        )
