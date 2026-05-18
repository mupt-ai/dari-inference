from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest
import agent_host.application.messages as messages_module
import agent_host.application.webhooks as webhooks_module
from sqlalchemy import select
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool

from agent_host.application import (
    AgentAccessError,
    AgentDeletedError,
    AgentWebhookService,
    CostEventService,
    MessageEventSpec,
    MessageProcessingResult,
    MessageService,
    OrganizationCreditExhaustedError,
    OrganizationOutstandingMessageLimitExceededError,
    SessionAccessError,
    SessionNotFoundError,
    AgentNotFoundError,
    ToolResultConflictError,
    UrlLibWebhookHttpDispatcher,
)
from agent_host.contracts import ToolResultEventRequest, UserMessageEventRequest
from agent_host.db import (
    Agent,
    AgentWebhook,
    CostEvent,
    Message,
    Organization,
    OrganizationCreditGrant,
    OrganizationMembership,
    Session,
    SessionBatch,
    SessionBatchItem,
    SessionEvent,
    User,
    Version,
    metadata,
)
from agent_host.domain import (
    MessageStatus,
    OrganizationRole,
    SessionBatchStatus,
    SessionStatus,
)
from agent_host.execution import InsecureTestCredentialCipher


async def build_session() -> tuple[AsyncSession, AsyncEngine]:
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
    )
    async with engine.begin() as connection:
        await connection.run_sync(metadata.create_all)

    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    return session_factory(), engine


async def seed_session(session: AsyncSession) -> Session:
    now = datetime.now(timezone.utc)
    user = User(
        id="usr_123",
        supabase_user_id="sup_123",
        email="owner@example.test",
        display_name="Owner",
        created_at=now,
    )
    organization = Organization(
        id="org_123",
        name="Support",
        slug="support",
        created_by_user_id=user.id,
        created_at=now,
    )
    membership = OrganizationMembership(
        organization_id=organization.id,
        user_id=user.id,
        role=OrganizationRole.OWNER,
        created_at=now,
    )
    credit_grant = OrganizationCreditGrant(
        id="ocg_123",
        organization_id=organization.id,
        amount_usd=Decimal("10.0000000000"),
        grant_kind="trial",
        source_type="system",
        source_id="initial_trial",
        created_by_user_id=user.id,
        expires_at=now.replace(year=now.year + 1),
        created_at=now,
    )
    agent = Agent(
        id="agt_123",
        name="support-agent",
        organization_id=organization.id,
        active_version_id=None,
        created_at=now,
    )
    version = Version(
        id="ver_123",
        agent_id=agent.id,
        source_snapshot_id=None,
        manifest_json={"name": "support-agent", "entrypoint": "src/agent.ts:agent"},
        source_bundle_key="source-bundles/ver_123.tar.gz",
        source_metadata=None,
        runtime_metadata_json=None,
        created_by_api_key_id=None,
        created_at=now,
    )
    agent.active_version_id = version.id
    session_record = Session(
        id="sess_123",
        organization_id=organization.id,
        agent_id=agent.id,
        version_id=version.id,
        created_by_user_id=user.id,
        status=SessionStatus.IDLE.value,
        last_message_id=None,
        last_message_status=None,
        created_at=now,
    )
    session.add_all(
        [user, organization, membership, credit_grant, agent, version, session_record]
    )
    await session.commit()
    return session_record


def _build_message_service(
    session_factory: async_sessionmaker[AsyncSession],
    dispatcher: CapturingDispatcher | None = None,
) -> MessageService:
    return MessageService(
        CostEventService(),
        lifecycle_webhook_service=AgentWebhookService(
            credential_cipher=InsecureTestCredentialCipher(),
            dispatcher=dispatcher or CapturingDispatcher(),
            session_factory=session_factory,
        ),
    )


async def seed_waiting_tool_call(
    session: AsyncSession,
    service: MessageService,
    *,
    tool_call_id: str = "call_ext_1",
    expires_at: datetime | None = None,
    output_schema: dict[str, object] | None = None,
) -> str:
    created = await service.send_session_events(
        session,
        session_id="sess_123",
        principal_id="org_123",
        events=[
            UserMessageEventRequest(content=[{"type": "text", "text": "use a tool"}])
        ],
    )
    message_id = created[0].message_id
    assert message_id is not None
    await service.start_next_queued_message(session, session_id="sess_123")

    message = await session.get(Message, message_id)
    session_record = await session.get(Session, "sess_123")
    assert message is not None
    assert session_record is not None
    message.status = MessageStatus.WAITING_FOR_TOOL.value
    session_record.last_message_status = MessageStatus.WAITING_FOR_TOOL.value
    request_expires_at = expires_at or datetime.now(timezone.utc) + timedelta(hours=1)
    await service.append_processing_events(
        session,
        session_id="sess_123",
        message_id=message_id,
        events=(
            MessageEventSpec(
                event_type="tool.call_requested",
                data={
                    "tool_call_id": tool_call_id,
                    "tool_name": "repo_search",
                    "arguments": {"query": "docs"},
                    "output_schema": output_schema,
                    "expires_at": request_expires_at.isoformat().replace("+00:00", "Z"),
                },
            ),
            MessageEventSpec(
                event_type="message.status_changed",
                data={
                    "message_id": message_id,
                    "from": MessageStatus.RUNNING.value,
                    "to": MessageStatus.WAITING_FOR_TOOL.value,
                    "attempt": message.attempt,
                },
            ),
        ),
        commit=False,
    )
    await session.commit()
    return message_id


@pytest.mark.asyncio
async def test_send_session_events_persists_fifo_sequence_numbers() -> None:
    session, engine = await build_session()
    await seed_session(session)
    service = _build_message_service(async_sessionmaker(engine, expire_on_commit=False))

    first = await service.send_session_events(
        session,
        session_id="sess_123",
        principal_id="org_123",
        events=[
            UserMessageEventRequest(
                content=[{"type": "text", "text": "first"}],
                metadata={"ticket_id": "T-1"},
            )
        ],
    )
    second = await service.send_session_events(
        session,
        session_id="sess_123",
        principal_id="org_123",
        events=[UserMessageEventRequest(content=[{"type": "text", "text": "second"}])],
    )

    messages = list(
        (
            await session.execute(
                select(Message)
                .where(Message.session_id == "sess_123")
                .order_by(Message.sequence_number.asc())
            )
        ).scalars()
    )
    session_record = await session.get(Session, "sess_123")
    events = list(
        (
            await session.execute(
                select(SessionEvent)
                .where(SessionEvent.session_id == "sess_123")
                .order_by(SessionEvent.sequence_number.asc())
            )
        ).scalars()
    )

    assert [event.event_id for event in first] == ["sess_123:evt_1"]
    assert [event.event_id for event in second] == ["sess_123:evt_4"]
    assert [message.sequence_number for message in messages] == [1, 2]
    assert [message.status for message in messages] == ["queued", "queued"]
    assert session_record is not None
    assert session_record.status == SessionStatus.RUNNING.value
    assert session_record.last_message_id == messages[1].id
    assert session_record.last_message_status == MessageStatus.QUEUED.value
    assert [event.event_type for event in events] == [
        "user.message",
        "session.status_changed",
        "message.status_changed",
        "user.message",
        "message.status_changed",
    ]
    assert [
        event.data["message_id"]
        for event in events
        if event.event_type == "user.message"
    ] == [
        messages[0].id,
        messages[1].id,
    ]

    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_send_session_events_captures_posthog_message_sent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session, engine = await build_session()
    await seed_session(session)
    service = _build_message_service(async_sessionmaker(engine, expire_on_commit=False))
    captured: list[dict[str, object]] = []

    async def record_capture(event: str, **kwargs: object) -> None:
        captured.append({"event": event, **kwargs})

    monkeypatch.setattr(messages_module, "capture_event", record_capture)

    created = await service.send_session_events(
        session,
        session_id="sess_123",
        principal_id="org_123",
        events=[
            UserMessageEventRequest(
                content=[
                    {"type": "text", "text": "hello"},
                    {"type": "text", "text": "again"},
                ]
            )
        ],
        idempotency_key="idem-1",
    )
    duplicate = await service.send_session_events(
        session,
        session_id="sess_123",
        principal_id="org_123",
        events=[UserMessageEventRequest(content=[{"type": "text", "text": "hello"}])],
        idempotency_key="idem-1",
    )

    message_id = created[0].message_id
    assert duplicate[0].event_id == created[0].event_id
    assert captured == [
        {
            "event": "session.message_sent",
            "distinct_id": "usr_123",
            "organization_id": "org_123",
            "properties": {
                "session_id": "sess_123",
                "message_id": message_id,
                "agent_id": "agt_123",
                "version_id": "ver_123",
                "content_part_count": 2,
            },
        }
    ]

    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_send_session_events_enforces_organization_outstanding_message_limit() -> (
    None
):
    session, engine = await build_session()
    await seed_session(session)
    organization = await session.get(Organization, "org_123")
    assert organization is not None
    organization.outstanding_message_limit = 2
    await session.commit()
    service = _build_message_service(async_sessionmaker(engine, expire_on_commit=False))

    first_message_id = await seed_waiting_tool_call(session, service)
    second = await service.send_session_events(
        session,
        session_id="sess_123",
        principal_id="org_123",
        events=[UserMessageEventRequest(content=[{"type": "text", "text": "second"}])],
    )

    with pytest.raises(OrganizationOutstandingMessageLimitExceededError) as exc_info:
        await service.send_session_events(
            session,
            session_id="sess_123",
            principal_id="org_123",
            events=[
                UserMessageEventRequest(content=[{"type": "text", "text": "third"}])
            ],
        )

    assert first_message_id is not None
    assert second[0].message_id is not None
    assert exc_info.value.limit == 2
    assert exc_info.value.outstanding == 2

    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_send_session_events_rejects_non_owner() -> None:
    session, engine = await build_session()
    await seed_session(session)
    service = _build_message_service(async_sessionmaker(engine, expire_on_commit=False))

    with pytest.raises(SessionAccessError):
        await service.send_session_events(
            session,
            session_id="sess_123",
            principal_id="org_other",
            events=[
                UserMessageEventRequest(content=[{"type": "text", "text": "hello"}])
            ],
        )

    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_send_session_events_rejects_deleted_agent() -> None:
    session, engine = await build_session()
    await seed_session(session)
    agent = await session.get(Agent, "agt_123")
    assert agent is not None
    agent.deleted_at = datetime.now(timezone.utc)
    await session.commit()
    service = _build_message_service(async_sessionmaker(engine, expire_on_commit=False))

    with pytest.raises(AgentDeletedError):
        await service.send_session_events(
            session,
            session_id="sess_123",
            principal_id="org_123",
            events=[UserMessageEventRequest(content=[{"type": "text", "text": "hi"}])],
        )

    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_send_session_events_rejects_exhausted_organization_credits() -> None:
    session, engine = await build_session()
    await seed_session(session)
    session.add(
        CostEvent(
            id="cost_exhausted_org_123",
            organization_id="org_123",
            event_kind="openrouter_llm_call",
            provider="openrouter",
            managed=True,
            total_cost_usd=Decimal("10.0000000000"),
        )
    )
    await session.commit()
    service = _build_message_service(async_sessionmaker(engine, expire_on_commit=False))

    with pytest.raises(OrganizationCreditExhaustedError):
        await service.send_session_events(
            session,
            session_id="sess_123",
            principal_id="org_123",
            events=[UserMessageEventRequest(content=[{"type": "text", "text": "hi"}])],
        )

    messages = list((await session.execute(select(Message))).scalars())
    assert messages == []

    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_send_session_events_rejects_unknown_session() -> None:
    session, engine = await build_session()
    service = _build_message_service(async_sessionmaker(engine, expire_on_commit=False))

    with pytest.raises(SessionNotFoundError):
        await service.send_session_events(
            session,
            session_id="sess_missing",
            principal_id="org_123",
            events=[
                UserMessageEventRequest(content=[{"type": "text", "text": "hello"}])
            ],
        )

    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_processing_persists_ordered_session_and_message_events() -> None:
    session, engine = await build_session()
    await seed_session(session)
    service = _build_message_service(async_sessionmaker(engine, expire_on_commit=False))

    created = await service.send_session_events(
        session,
        session_id="sess_123",
        principal_id="org_123",
        events=[UserMessageEventRequest(content=[{"type": "text", "text": "hello"}])],
    )
    message_id = created[0].message_id
    assert message_id is not None

    running = await service.start_next_queued_message(
        session,
        session_id="sess_123",
    )
    assert running is not None

    response = await service.complete_processed_message(
        session,
        session_id="sess_123",
        message_id=message_id,
        result=MessageProcessingResult(
            status="completed",
            output={"parts": [{"type": "text", "text": "done"}]},
            events=(
                MessageEventSpec(
                    event_type="assistant.message_completed",
                    data={"content": [{"type": "text", "text": "done"}]},
                ),
            ),
        ),
    )
    message_snapshot = await service.get_message_event_snapshot(
        session,
        message_id=response.id,
        principal_id="org_123",
    )
    session_events = await service.list_session_events(
        session,
        session_id="sess_123",
        principal_id="org_123",
    )
    session_record = await session.get(Session, "sess_123")

    assert response.status == MessageStatus.COMPLETED
    assert message_snapshot.status is MessageStatus.COMPLETED
    assert [event.event_id for event in message_snapshot.events] == [
        "sess_123:evt_3",
        "sess_123:evt_4",
        "sess_123:evt_5",
        "sess_123:evt_6",
    ]
    assert [event.event_type for event in message_snapshot.events] == [
        "message.status_changed",
        "message.status_changed",
        "assistant.message_completed",
        "message.status_changed",
    ]
    assert [event.event_type for event in session_events] == [
        "user.message",
        "session.status_changed",
        "message.status_changed",
        "message.status_changed",
        "assistant.message_completed",
        "message.status_changed",
        "session.status_changed",
    ]
    assert session_record is not None
    assert session_record.status == SessionStatus.IDLE.value
    assert session_record.last_message_status == MessageStatus.COMPLETED.value

    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_completed_processing_does_not_synthesize_assistant_event_from_output() -> (
    None
):
    session, engine = await build_session()
    await seed_session(session)
    service = _build_message_service(async_sessionmaker(engine, expire_on_commit=False))

    created = await service.send_session_events(
        session,
        session_id="sess_123",
        principal_id="org_123",
        events=[UserMessageEventRequest(content=[{"type": "text", "text": "hello"}])],
    )
    message_id = created[0].message_id
    assert message_id is not None
    await service.start_next_queued_message(session, session_id="sess_123")

    await service.complete_processed_message(
        session,
        session_id="sess_123",
        message_id=message_id,
        result=MessageProcessingResult(
            status="completed",
            output={"parts": [{"type": "text", "text": "fallback"}]},
            events=(
                MessageEventSpec(event_type="pi.agent_end", data={"messages": []}),
            ),
        ),
    )

    events = await service.list_session_events(
        session,
        session_id="sess_123",
        principal_id="org_123",
    )
    assert not any(
        event.event_type == "assistant.message_completed" for event in events
    )

    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_start_next_queued_message_returns_existing_running_message_idempotently() -> (
    None
):
    session, engine = await build_session()
    await seed_session(session)
    service = _build_message_service(async_sessionmaker(engine, expire_on_commit=False))

    created = await service.send_session_events(
        session,
        session_id="sess_123",
        principal_id="org_123",
        events=[UserMessageEventRequest(content=[{"type": "text", "text": "hello"}])],
    )
    message_id = created[0].message_id
    assert message_id is not None

    first = await service.start_next_queued_message(session, session_id="sess_123")
    second = await service.start_next_queued_message(session, session_id="sess_123")
    events = (
        await session.scalars(
            select(SessionEvent)
            .where(SessionEvent.session_id == "sess_123")
            .order_by(SessionEvent.sequence_number.asc())
        )
    ).all()

    assert first is not None
    assert second is not None
    assert first.id == message_id
    assert second.id == message_id
    assert [event.event_type for event in events].count("message.status_changed") == 2

    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_complete_processed_message_records_actual_previous_status() -> None:
    session, engine = await build_session()
    await seed_session(session)
    service = _build_message_service(async_sessionmaker(engine, expire_on_commit=False))

    created = await service.send_session_events(
        session,
        session_id="sess_123",
        principal_id="org_123",
        events=[UserMessageEventRequest(content=[{"type": "text", "text": "hello"}])],
    )
    message_id = created[0].message_id
    assert message_id is not None
    message = await service.start_next_queued_message(session, session_id="sess_123")
    assert message is not None
    db_message = await session.get(Message, message_id)
    assert db_message is not None
    db_message.status = MessageStatus.WAITING_FOR_TOOL.value

    await service.complete_processed_message(
        session,
        session_id="sess_123",
        message_id=message_id,
        result=MessageProcessingResult(
            status="completed",
            output={"parts": []},
            events=(),
        ),
    )

    events = await service.list_session_events(
        session,
        session_id="sess_123",
        principal_id="org_123",
    )
    terminal_status = [
        event
        for event in events
        if event.event_type == "message.status_changed"
        and event.data.get("to") == MessageStatus.COMPLETED.value
    ][0]
    assert terminal_status.data["from"] == MessageStatus.WAITING_FOR_TOOL.value

    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_complete_processed_message_is_idempotent_for_terminal_message() -> None:
    session, engine = await build_session()
    await seed_session(session)
    service = _build_message_service(async_sessionmaker(engine, expire_on_commit=False))

    created = await service.send_session_events(
        session,
        session_id="sess_123",
        principal_id="org_123",
        events=[UserMessageEventRequest(content=[{"type": "text", "text": "hello"}])],
    )
    message_id = created[0].message_id
    assert message_id is not None
    await service.start_next_queued_message(session, session_id="sess_123")

    result = MessageProcessingResult(
        status="completed",
        output={"parts": [{"type": "text", "text": "done"}]},
        events=(
            MessageEventSpec(
                event_type="assistant.message_completed",
                data={"content": [{"type": "text", "text": "done"}]},
            ),
        ),
    )
    await service.complete_processed_message(
        session,
        session_id="sess_123",
        message_id=message_id,
        result=result,
    )
    await service.complete_processed_message(
        session,
        session_id="sess_123",
        message_id=message_id,
        result=result,
    )
    events = (
        await session.scalars(
            select(SessionEvent)
            .where(SessionEvent.session_id == "sess_123")
            .order_by(SessionEvent.sequence_number.asc())
        )
    ).all()

    assert [event.event_type for event in events] == [
        "user.message",
        "session.status_changed",
        "message.status_changed",
        "message.status_changed",
        "assistant.message_completed",
        "message.status_changed",
        "session.status_changed",
    ]

    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_append_processing_events_persists_non_terminal_events() -> None:
    session, engine = await build_session()
    await seed_session(session)
    service = _build_message_service(async_sessionmaker(engine, expire_on_commit=False))

    created = await service.send_session_events(
        session,
        session_id="sess_123",
        principal_id="org_123",
        events=[UserMessageEventRequest(content=[{"type": "text", "text": "hello"}])],
    )
    message_id = created[0].message_id
    assert message_id is not None

    await service.start_next_queued_message(
        session,
        session_id="sess_123",
    )
    appended = await service.append_processing_events(
        session,
        session_id="sess_123",
        message_id=message_id,
        events=(
            MessageEventSpec(
                event_type="tool.call_started",
                data={"tool_call_id": "tool_1", "tool_name": "read"},
            ),
            MessageEventSpec(
                event_type="tool.call_completed",
                data={"tool_call_id": "tool_1", "tool_name": "read", "result": {}},
            ),
        ),
    )

    assert [event.event_type for event in appended] == [
        "tool.call_started",
        "tool.call_completed",
    ]

    message_snapshot = await service.get_message_event_snapshot(
        session,
        message_id=message_id,
        principal_id="org_123",
    )
    assert [event.event_type for event in message_snapshot.events] == [
        "message.status_changed",
        "message.status_changed",
        "tool.call_started",
        "tool.call_completed",
    ]

    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_append_processing_events_deduplicates_status_changes() -> None:
    session, engine = await build_session()
    await seed_session(session)
    service = _build_message_service(async_sessionmaker(engine, expire_on_commit=False))

    created = await service.send_session_events(
        session,
        session_id="sess_123",
        principal_id="org_123",
        events=[UserMessageEventRequest(content=[{"type": "text", "text": "hello"}])],
    )
    message_id = created[0].message_id
    assert message_id is not None

    status_event = MessageEventSpec(
        event_type="message.status_changed",
        data={
            "message_id": message_id,
            "from": "running",
            "to": "waiting_for_tool",
            "attempt": 1,
        },
    )
    await service.append_processing_events(
        session,
        session_id="sess_123",
        message_id=message_id,
        events=(status_event,),
    )
    await service.append_processing_events(
        session,
        session_id="sess_123",
        message_id=message_id,
        events=(status_event,),
    )

    events = (
        await session.scalars(
            select(SessionEvent).where(
                SessionEvent.session_id == "sess_123",
                SessionEvent.event_type == "message.status_changed",
            )
        )
    ).all()
    assert sum(event.data.get("to") == "waiting_for_tool" for event in events) == 1

    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_append_processing_events_canonicalizes_agent_end_summary() -> None:
    session, engine = await build_session()
    await seed_session(session)
    service = _build_message_service(async_sessionmaker(engine, expire_on_commit=False))

    created = await service.send_session_events(
        session,
        session_id="sess_123",
        principal_id="org_123",
        events=[UserMessageEventRequest(content=[{"type": "text", "text": "hello"}])],
    )
    message_id = created[0].message_id
    assert message_id is not None
    await service.start_next_queued_message(session, session_id="sess_123")

    appended = await service.append_processing_events(
        session,
        session_id="sess_123",
        message_id=message_id,
        events=(
            MessageEventSpec(
                event_type="pi.agent_end",
                data={
                    "messages": [
                        {
                            "role": "assistant",
                            "content": [{"type": "text", "text": "final"}],
                        }
                    ]
                },
            ),
        ),
    )

    assert [event.event_type for event in appended] == ["assistant.message_completed"]
    assert appended[0].data == {"content": [{"type": "text", "text": "final"}]}

    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_submit_tool_result_duplicate_resignals_waiting_message() -> None:
    session, engine = await build_session()
    await seed_session(session)
    service = _build_message_service(async_sessionmaker(engine, expire_on_commit=False))
    message_id = await seed_waiting_tool_call(session, service)
    request = ToolResultEventRequest(
        message_id=message_id,
        tool_call_id="call_ext_1",
        result={"matches": ["docs/tools/custom.mdx"]},
        is_error=False,
    )

    created, should_signal = await service.submit_tool_result_event(
        session,
        session_id="sess_123",
        principal_id="org_123",
        event=request,
    )
    duplicate, duplicate_should_signal = await service.submit_tool_result_event(
        session,
        session_id="sess_123",
        principal_id="org_123",
        event=request,
    )
    result_events = (
        await session.scalars(
            select(SessionEvent).where(
                SessionEvent.event_type == "tool.result_submitted"
            )
        )
    ).all()

    assert should_signal is True
    assert duplicate_should_signal is True
    assert [event.event_id for event in duplicate] == [created[0].event_id]
    assert len(result_events) == 1

    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_submit_tool_result_duplicate_for_previous_call_is_idempotent() -> None:
    session, engine = await build_session()
    await seed_session(session)
    service = _build_message_service(async_sessionmaker(engine, expire_on_commit=False))
    message_id = await seed_waiting_tool_call(session, service, tool_call_id="call_old")
    request = ToolResultEventRequest(
        message_id=message_id,
        tool_call_id="call_old",
        result={"matches": ["docs/tools/custom.mdx"]},
        is_error=False,
    )
    created, should_signal = await service.submit_tool_result_event(
        session,
        session_id="sess_123",
        principal_id="org_123",
        event=request,
    )
    await service.append_processing_events(
        session,
        session_id="sess_123",
        message_id=message_id,
        events=(
            MessageEventSpec(
                event_type="tool.call_requested",
                data={
                    "tool_call_id": "call_current",
                    "tool_name": "repo_search",
                    "arguments": {"query": "current"},
                    "output_schema": None,
                    "expires_at": (datetime.now(timezone.utc) + timedelta(hours=1))
                    .isoformat()
                    .replace("+00:00", "Z"),
                },
            ),
        ),
    )

    duplicate, duplicate_should_signal = await service.submit_tool_result_event(
        session,
        session_id="sess_123",
        principal_id="org_123",
        event=request,
    )

    assert should_signal is True
    assert duplicate_should_signal is False
    assert [event.event_id for event in duplicate] == [created[0].event_id]

    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_submit_tool_result_after_message_not_waiting_conflict_paths() -> None:
    session, engine = await build_session()
    await seed_session(session)
    service = _build_message_service(async_sessionmaker(engine, expire_on_commit=False))
    message_id = await seed_waiting_tool_call(session, service)
    request = ToolResultEventRequest(
        message_id=message_id,
        tool_call_id="call_ext_1",
        result={"matches": ["docs/tools/custom.mdx"]},
        is_error=False,
    )
    created, should_signal = await service.submit_tool_result_event(
        session,
        session_id="sess_123",
        principal_id="org_123",
        event=request,
    )
    message = await session.get(Message, message_id)
    assert message is not None
    message.status = MessageStatus.COMPLETED.value
    await session.commit()

    duplicate, duplicate_should_signal = await service.submit_tool_result_event(
        session,
        session_id="sess_123",
        principal_id="org_123",
        event=request,
    )
    with pytest.raises(ToolResultConflictError, match="different result"):
        await service.submit_tool_result_event(
            session,
            session_id="sess_123",
            principal_id="org_123",
            event=ToolResultEventRequest(
                message_id=message_id,
                tool_call_id="call_ext_1",
                result={"matches": []},
                is_error=False,
            ),
        )
    with pytest.raises(ToolResultConflictError, match="not waiting"):
        await service.submit_tool_result_event(
            session,
            session_id="sess_123",
            principal_id="org_123",
            event=ToolResultEventRequest(
                message_id=message_id,
                tool_call_id="call_other",
                result={},
                is_error=False,
            ),
        )

    assert should_signal is True
    assert duplicate_should_signal is False
    assert [event.event_id for event in duplicate] == [created[0].event_id]

    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_submit_tool_result_rejects_different_duplicate_results() -> None:
    session, engine = await build_session()
    await seed_session(session)
    service = _build_message_service(async_sessionmaker(engine, expire_on_commit=False))
    message_id = await seed_waiting_tool_call(session, service)
    await service.submit_tool_result_event(
        session,
        session_id="sess_123",
        principal_id="org_123",
        event=ToolResultEventRequest(
            message_id=message_id,
            tool_call_id="call_ext_1",
            result={"matches": ["first"]},
            is_error=False,
        ),
    )

    with pytest.raises(ToolResultConflictError, match="different result"):
        await service.submit_tool_result_event(
            session,
            session_id="sess_123",
            principal_id="org_123",
            event=ToolResultEventRequest(
                message_id=message_id,
                tool_call_id="call_ext_1",
                result={"matches": ["second"]},
                is_error=False,
            ),
        )

    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_submit_tool_result_rejects_previous_call_different_result() -> None:
    session, engine = await build_session()
    await seed_session(session)
    service = _build_message_service(async_sessionmaker(engine, expire_on_commit=False))
    message_id = await seed_waiting_tool_call(session, service, tool_call_id="call_old")
    await service.submit_tool_result_event(
        session,
        session_id="sess_123",
        principal_id="org_123",
        event=ToolResultEventRequest(
            message_id=message_id,
            tool_call_id="call_old",
            result={"matches": ["first"]},
            is_error=False,
        ),
    )
    await service.append_processing_events(
        session,
        session_id="sess_123",
        message_id=message_id,
        events=(
            MessageEventSpec(
                event_type="tool.call_requested",
                data={
                    "tool_call_id": "call_current",
                    "tool_name": "repo_search",
                    "arguments": {"query": "current"},
                    "output_schema": None,
                    "expires_at": (datetime.now(timezone.utc) + timedelta(hours=1))
                    .isoformat()
                    .replace("+00:00", "Z"),
                },
            ),
        ),
    )

    with pytest.raises(ToolResultConflictError, match="different result"):
        await service.submit_tool_result_event(
            session,
            session_id="sess_123",
            principal_id="org_123",
            event=ToolResultEventRequest(
                message_id=message_id,
                tool_call_id="call_old",
                result={"matches": ["second"]},
                is_error=False,
            ),
        )

    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_submit_tool_result_validates_output_schema() -> None:
    session, engine = await build_session()
    await seed_session(session)
    service = _build_message_service(async_sessionmaker(engine, expire_on_commit=False))
    message_id = await seed_waiting_tool_call(
        session,
        service,
        output_schema={"type": "object", "required": ["matches"]},
    )

    with pytest.raises(ValueError, match="output schema validation"):
        await service.submit_tool_result_event(
            session,
            session_id="sess_123",
            principal_id="org_123",
            event=ToolResultEventRequest(
                message_id=message_id,
                tool_call_id="call_ext_1",
                result={"wrong": []},
                is_error=False,
            ),
        )

    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_submit_tool_result_rejects_failed_call() -> None:
    session, engine = await build_session()
    await seed_session(session)
    service = _build_message_service(async_sessionmaker(engine, expire_on_commit=False))
    message_id = await seed_waiting_tool_call(session, service)
    await service.append_processing_events(
        session,
        session_id="sess_123",
        message_id=message_id,
        events=(
            MessageEventSpec(
                event_type="tool.call_failed",
                data={
                    "tool_call_id": "call_ext_1",
                    "tool_name": "repo_search",
                    "error": "External tool repo_search timed out.",
                    "is_error": True,
                    "reason": "timeout",
                },
            ),
        ),
    )

    with pytest.raises(ToolResultConflictError, match="No matching pending"):
        await service.submit_tool_result_event(
            session,
            session_id="sess_123",
            principal_id="org_123",
            event=ToolResultEventRequest(
                message_id=message_id,
                tool_call_id="call_ext_1",
                result={"matches": []},
                is_error=False,
            ),
        )

    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_submit_tool_result_rejects_old_call_when_later_call_is_pending() -> None:
    session, engine = await build_session()
    await seed_session(session)
    service = _build_message_service(async_sessionmaker(engine, expire_on_commit=False))
    message_id = await seed_waiting_tool_call(session, service, tool_call_id="call_old")
    await service.append_processing_events(
        session,
        session_id="sess_123",
        message_id=message_id,
        events=(
            MessageEventSpec(
                event_type="tool.call_requested",
                data={
                    "tool_call_id": "call_current",
                    "tool_name": "repo_search",
                    "arguments": {"query": "current"},
                    "output_schema": None,
                    "expires_at": (datetime.now(timezone.utc) + timedelta(hours=1))
                    .isoformat()
                    .replace("+00:00", "Z"),
                },
            ),
        ),
    )

    with pytest.raises(ToolResultConflictError, match="No matching pending"):
        await service.submit_tool_result_event(
            session,
            session_id="sess_123",
            principal_id="org_123",
            event=ToolResultEventRequest(
                message_id=message_id,
                tool_call_id="call_old",
                result={"matches": []},
                is_error=False,
            ),
        )

    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_submit_tool_result_rejects_expired_call() -> None:
    session, engine = await build_session()
    await seed_session(session)
    service = _build_message_service(async_sessionmaker(engine, expire_on_commit=False))
    message_id = await seed_waiting_tool_call(
        session,
        service,
        expires_at=datetime.now(timezone.utc) - timedelta(seconds=1),
    )

    with pytest.raises(ToolResultConflictError, match="No matching pending"):
        await service.submit_tool_result_event(
            session,
            session_id="sess_123",
            principal_id="org_123",
            event=ToolResultEventRequest(
                message_id=message_id,
                tool_call_id="call_ext_1",
                result={"matches": []},
                is_error=False,
            ),
        )

    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_append_processing_events_empty_and_missing_message_paths() -> None:
    session, engine = await build_session()
    await seed_session(session)
    service = _build_message_service(async_sessionmaker(engine, expire_on_commit=False))

    assert (
        await service.append_processing_events(
            session,
            session_id="sess_123",
            message_id="msg_missing",
            events=(),
        )
        == []
    )
    with pytest.raises(messages_module.MessageNotFoundError):
        await service.append_processing_events(
            session,
            session_id="sess_123",
            message_id="msg_missing",
            events=(
                MessageEventSpec(
                    event_type="tool.call_started",
                    data={"tool_call_id": "call_1"},
                ),
            ),
        )

    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_message_service_private_validation_helpers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session, engine = await build_session()
    await seed_session(session)
    service = _build_message_service(async_sessionmaker(engine, expire_on_commit=False))

    with pytest.raises(ValueError, match="file_id"):
        await service._validate_message_parts(
            session,
            parts=[{"type": "file"}],
            principal_id="org_123",
        )

    async def lookup_existing_file(
        session_arg: object,
        *,
        file_id: str,
        principal_id: str,
    ) -> SimpleNamespace:
        assert session_arg is session
        assert (file_id, principal_id) == ("file_123", "org_123")
        return SimpleNamespace(record=object(), exists=True)

    monkeypatch.setattr(
        messages_module,
        "lookup_file_for_principal",
        lookup_existing_file,
    )
    await service._validate_message_parts(
        session,
        parts=[{"type": "file", "file_id": "file_123"}],
        principal_id="org_123",
    )

    with pytest.raises(messages_module.SessionNotFoundError):
        await service._require_session_by_id(
            session,
            session_id="sess_missing",
            lock_for_update=False,
        )

    event_without_expiry = SessionEvent(
        id="evt_no_expiry",
        session_id="sess_123",
        sequence_number=1,
        message_id="msg_123",
        event_type="tool.call_requested",
        source="platform",
        actor_type="tool",
        data={},
    )
    event_with_bad_expiry = SessionEvent(
        id="evt_bad_expiry",
        session_id="sess_123",
        sequence_number=2,
        message_id="msg_123",
        event_type="tool.call_requested",
        source="platform",
        actor_type="tool",
        data={"expires_at": "not-a-date"},
    )
    assert service._tool_call_request_is_expired(event_without_expiry) is False
    assert service._tool_call_request_is_expired(event_with_bad_expiry) is True

    await session.close()
    await engine.dispose()


class CapturingDispatcher:
    def __init__(self) -> None:
        self.posts: list[dict[str, object]] = []
        self.validated_urls: list[str] = []

    async def validate_url(self, webhook_url: str) -> None:
        self.validated_urls.append(webhook_url)

    async def post_json(
        self,
        *,
        webhook_url: str,
        payload: dict[str, object],
        signing_secret: str,
    ) -> None:
        self.posts.append(
            {
                "webhook_url": webhook_url,
                "payload": payload,
                "signing_secret": signing_secret,
            }
        )


def test_webhook_subscribes_uses_stored_event_types_without_revalidation() -> None:
    webhook = AgentWebhook(
        agent_id="agt_test",
        webhook_url="https://example.com/webhook",
        event_types=["legacy.unsupported"],
        signing_secret_ciphertext="ciphertext",
        signing_secret_key_name="test",
    )

    assert not webhooks_module._webhook_subscribes(webhook, "tool.call_requested")
    assert webhooks_module._webhook_subscribes(webhook, "legacy.unsupported")

    webhook.event_types = ["session.completed"]
    assert webhooks_module._webhook_subscribes(webhook, "session.completed")
    assert not webhooks_module._webhook_subscribes(webhook, "tool.call_requested")


def test_tool_call_webhook_payload_includes_optional_fields() -> None:
    payload = webhooks_module.ToolCallWebhookPayload(
        id="delivery_1",
        type="tool.call_requested",
        session_id="sess_123",
        message_id="msg_123",
        tool_call_id="call_1",
        tool_name="search",
        arguments={"query": "docs"},
        input_schema={"type": "object"},
        output_schema={"type": "object", "required": ["matches"]},
        expires_at="2026-01-01T00:00:00Z",
        submit_url="https://api.dari.dev/v1/sessions/sess_123/events",
    )

    assert payload.to_json_dict() == {
        "id": "delivery_1",
        "type": "tool.call_requested",
        "session_id": "sess_123",
        "message_id": "msg_123",
        "tool_call_id": "call_1",
        "tool_name": "search",
        "arguments": {"query": "docs"},
        "input_schema": {"type": "object"},
        "output_schema": {"type": "object", "required": ["matches"]},
        "expires_at": "2026-01-01T00:00:00Z",
        "submit_url": "https://api.dari.dev/v1/sessions/sess_123/events",
    }


@pytest.mark.asyncio
async def test_url_lib_webhook_dispatcher_validation_and_post_paths(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dispatcher = UrlLibWebhookHttpDispatcher(
        allow_private_networks=False,
        require_https=True,
    )
    assert webhooks_module._NoRedirectHandler().redirect_request(object()) is None

    with pytest.raises(ValueError, match="userinfo"):
        dispatcher._validate_url("https://user:pass@example.com/webhook")
    with pytest.raises(ValueError, match="invalid port"):
        dispatcher._validate_url("https://example.com:bad/webhook")

    monkeypatch.setattr(
        webhooks_module.socket,
        "getaddrinfo",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            webhooks_module.socket.gaierror("missing")
        ),
    )
    with pytest.raises(ValueError, match="could not be resolved"):
        dispatcher._validate_url("https://example.com/webhook")

    monkeypatch.setattr(
        webhooks_module.socket,
        "getaddrinfo",
        lambda *args, **kwargs: [],
    )
    with pytest.raises(ValueError, match="could not be resolved"):
        dispatcher._validate_url("https://example.com/webhook")

    post_calls: list[dict[str, object]] = []

    async def fake_to_thread(func, *args, **kwargs):
        post_calls.append({"func": func, "args": args, "kwargs": kwargs})

    monkeypatch.setattr(webhooks_module.asyncio, "to_thread", fake_to_thread)
    await dispatcher.post_json(
        webhook_url="https://example.com/webhook",
        payload={"id": "delivery_1"},
        signing_secret="whsec_test",
    )
    assert post_calls[0]["kwargs"] == {
        "webhook_url": "https://example.com/webhook",
        "payload": {"id": "delivery_1"},
        "signing_secret": "whsec_test",
    }


def test_url_lib_webhook_dispatcher_post_json_sync_signs_and_maps_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dispatcher = UrlLibWebhookHttpDispatcher(allow_private_networks=True)
    open_calls: list[dict[str, object]] = []

    class FakeResponse:
        status = 204

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, traceback) -> None:
            return None

    class FakeOpener:
        def open(self, request, *, timeout: float):
            open_calls.append(
                {
                    "request": request,
                    "timeout": timeout,
                    "body": request.data,
                    "signature": request.headers["Dari-webhook-signature"],
                }
            )
            return FakeResponse()

    monkeypatch.setattr(webhooks_module, "build_opener", lambda handler: FakeOpener())
    monkeypatch.setattr(webhooks_module.time, "time", lambda: 1_800_000_000)

    dispatcher._post_json_sync(
        webhook_url="https://example.com/webhook",
        payload={"id": "delivery_1", "ok": True},
        signing_secret="whsec_test",
    )

    assert open_calls[0]["timeout"] == dispatcher.timeout_seconds
    assert open_calls[0]["body"] == b'{"id":"delivery_1","ok":true}'
    assert str(open_calls[0]["signature"]).startswith("v1=")

    class FailingOpener:
        def open(self, request, *, timeout: float):
            del request, timeout
            raise webhooks_module.HTTPError(
                "https://example.com/webhook",
                500,
                "boom",
                hdrs=None,
                fp=None,
            )

    monkeypatch.setattr(
        webhooks_module, "build_opener", lambda handler: FailingOpener()
    )
    with pytest.raises(webhooks_module.URLError, match="HTTP 500"):
        dispatcher._post_json_sync(
            webhook_url="https://example.com/webhook",
            payload={"id": "delivery_2"},
            signing_secret="whsec_test",
        )


@pytest.mark.asyncio
async def test_upsert_webhook_config_rejects_urls_dispatcher_would_refuse() -> None:
    session, engine = await build_session()
    try:
        await seed_session(session)
        service = AgentWebhookService(
            credential_cipher=InsecureTestCredentialCipher(),
            dispatcher=UrlLibWebhookHttpDispatcher(
                allow_private_networks=False,
                require_https=True,
            ),
            session_factory=async_sessionmaker(engine, expire_on_commit=False),
        )

        with pytest.raises(ValueError, match="absolute http"):
            await service.upsert_config(
                session,
                agent_id="agt_123",
                principal_id="org_123",
                webhook_url="http://example.com/webhook",
            )
        assert await session.get(AgentWebhook, "agt_123") is None
        await session.rollback()

        with pytest.raises(ValueError, match="public IP"):
            await service.upsert_config(
                session,
                agent_id="agt_123",
                principal_id="org_123",
                webhook_url="https://127.0.0.1/webhook",
            )
        assert await session.get(AgentWebhook, "agt_123") is None
    finally:
        await session.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_webhook_config_update_delete_and_rotate_paths() -> None:
    session, engine = await build_session()
    try:
        await seed_session(session)
        service = AgentWebhookService(
            credential_cipher=InsecureTestCredentialCipher(),
            dispatcher=CapturingDispatcher(),
            session_factory=async_sessionmaker(engine, expire_on_commit=False),
        )

        created = await service.upsert_config(
            session,
            agent_id="agt_123",
            principal_id="org_123",
            webhook_url="https://example.com/one",
        )
        updated = await service.upsert_config(
            session,
            agent_id="agt_123",
            principal_id="org_123",
            webhook_url="https://example.com/two",
            event_types=("tool.call_requested", "session.completed"),
        )
        rotated = await service.rotate_secret(
            session,
            agent_id="agt_123",
            principal_id="org_123",
        )
        deleted = await service.delete_config(
            session,
            agent_id="agt_123",
            principal_id="org_123",
        )
        with pytest.raises(AgentNotFoundError, match="not configured"):
            await service.rotate_secret(
                session,
                agent_id="agt_123",
                principal_id="org_123",
            )

        assert created.signing_secret is not None
        assert created.event_types == ("tool.call_requested",)
        assert updated.webhook_url == "https://example.com/two"
        assert updated.event_types == ("tool.call_requested", "session.completed")
        assert updated.signing_secret is None
        assert rotated.event_types == ("tool.call_requested", "session.completed")
        assert rotated.signing_secret is not None
        assert deleted.signing_enabled is False
        assert deleted.event_types == ()
    finally:
        await session.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_deliver_tool_call_requested_posts_flat_signed_payload() -> None:
    session, engine = await build_session()
    try:
        await seed_session(session)
        message_service = _build_message_service(
            async_sessionmaker(engine, expire_on_commit=False)
        )
        message_id = await seed_waiting_tool_call(session, message_service)
        cipher = InsecureTestCredentialCipher()
        session.add(
            AgentWebhook(
                agent_id="agt_123",
                webhook_url="https://example.com/webhook",
                signing_secret_ciphertext=await cipher.encrypt("whsec_test"),
                signing_secret_key_name=cipher.key_name,
            )
        )
        await session.commit()

        dispatcher = CapturingDispatcher()
        service = AgentWebhookService(
            credential_cipher=cipher,
            dispatcher=dispatcher,
            session_factory=async_sessionmaker(engine, expire_on_commit=False),
            public_api_base_url="https://api.dari.dev",
        )
        await service.deliver_tool_call_requested(
            session,
            session_id="sess_123",
            message_id=message_id,
            tool_call_id="call_ext_1",
        )

        assert len(dispatcher.posts) == 1
        post = dispatcher.posts[0]
        assert post["webhook_url"] == "https://example.com/webhook"
        assert post["signing_secret"] == "whsec_test"
        assert post["payload"] == {
            "id": f"sess_123:{message_id}:call_ext_1",
            "type": "tool.call_requested",
            "session_id": "sess_123",
            "message_id": message_id,
            "tool_call_id": "call_ext_1",
            "tool_name": "repo_search",
            "arguments": {"query": "docs"},
            "expires_at": post["payload"]["expires_at"],
            "submit_url": "https://api.dari.dev/v1/sessions/sess_123/events",
        }
    finally:
        await session.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_deliver_tool_call_requested_releases_db_before_posting() -> None:
    session, engine = await build_session()
    try:
        await seed_session(session)
        message_service = _build_message_service(
            async_sessionmaker(engine, expire_on_commit=False)
        )
        message_id = await seed_waiting_tool_call(session, message_service)
        cipher = InsecureTestCredentialCipher()
        session.add(
            AgentWebhook(
                agent_id="agt_123",
                webhook_url="https://example.com/webhook",
                signing_secret_ciphertext=await cipher.encrypt("whsec_test"),
                signing_secret_key_name=cipher.key_name,
            )
        )
        await session.commit()

        class TransactionCapturingDispatcher(CapturingDispatcher):
            def __init__(self) -> None:
                super().__init__()
                self.in_transaction_during_post: bool | None = None

            async def post_json(
                self,
                *,
                webhook_url: str,
                payload: dict[str, object],
                signing_secret: str,
            ) -> None:
                self.in_transaction_during_post = session.in_transaction()
                await super().post_json(
                    webhook_url=webhook_url,
                    payload=payload,
                    signing_secret=signing_secret,
                )

        dispatcher = TransactionCapturingDispatcher()
        service = AgentWebhookService(
            credential_cipher=cipher,
            dispatcher=dispatcher,
            session_factory=async_sessionmaker(engine, expire_on_commit=False),
        )
        await service.deliver_tool_call_requested(
            session,
            session_id="sess_123",
            message_id=message_id,
            tool_call_id="call_ext_1",
        )

        assert dispatcher.in_transaction_during_post is False
    finally:
        await session.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_webhook_delivery_noop_and_error_paths() -> None:
    session, engine = await build_session()
    try:
        await seed_session(session)
        message_service = _build_message_service(
            async_sessionmaker(engine, expire_on_commit=False)
        )
        message_id = await seed_waiting_tool_call(session, message_service)
        service = AgentWebhookService(
            credential_cipher=InsecureTestCredentialCipher(),
            dispatcher=CapturingDispatcher(),
            session_factory=async_sessionmaker(engine, expire_on_commit=False),
        )

        assert (
            await service.deliver_tool_call_requested(
                session,
                session_id="sess_123",
                message_id=message_id,
                tool_call_id="call_ext_1",
            )
            is None
        )

        agent = await session.get(Agent, "agt_123")
        assert agent is not None
        agent.deleted_at = datetime.now(timezone.utc)
        await session.commit()
        assert (
            await service.deliver_tool_call_requested(
                session,
                session_id="sess_123",
                message_id=message_id,
                tool_call_id="call_ext_1",
            )
            is None
        )

        missing_session_event = SessionEvent(
            id="sess_missing:evt_1",
            session_id="sess_missing",
            sequence_number=1,
            message_id="msg_missing",
            event_type="tool.call_requested",
            source="platform",
            actor_type="tool",
            data={"tool_call_id": "call_missing", "tool_name": "search"},
            created_at=datetime.now(timezone.utc),
        )
        session.add(missing_session_event)
        await session.commit()
        with pytest.raises(SessionNotFoundError):
            await service.deliver_tool_call_requested(
                session,
                session_id="sess_missing",
                message_id="msg_missing",
                tool_call_id="call_missing",
            )

        with pytest.raises(RuntimeError, match="No tool.call_requested"):
            await service._load_tool_call_requested_event(
                session,
                session_id="sess_123",
                message_id=message_id,
                tool_call_id="call_missing",
            )
        with pytest.raises(RuntimeError, match="tool_name"):
            service._build_payload(
                SessionEvent(
                    id="evt_missing_tool_name",
                    session_id="sess_123",
                    sequence_number=99,
                    message_id=message_id,
                    event_type="tool.call_requested",
                    source="platform",
                    actor_type="tool",
                    data={"tool_call_id": "call_1"},
                    created_at=datetime.now(timezone.utc),
                )
            )
    finally:
        await session.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_webhook_agent_lookup_errors() -> None:
    session, engine = await build_session()
    try:
        await seed_session(session)
        service = AgentWebhookService(
            credential_cipher=InsecureTestCredentialCipher(),
            dispatcher=CapturingDispatcher(),
            session_factory=async_sessionmaker(engine, expire_on_commit=False),
        )

        with pytest.raises(AgentNotFoundError):
            await service.get_config(
                session,
                agent_id="agt_missing",
                principal_id="org_123",
            )
        with pytest.raises(AgentAccessError):
            await service.get_config(
                session,
                agent_id="agt_123",
                principal_id="org_other",
            )
    finally:
        await session.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_store_message_result_delivers_session_lifecycle_webhook() -> None:
    session, engine = await build_session()
    try:
        session_record = await seed_session(session)
        session_record.metadata_json = {"managed_run_id": "run_123", "kind": "tester"}
        cipher = InsecureTestCredentialCipher()
        session.add(
            AgentWebhook(
                agent_id="agt_123",
                webhook_url="https://example.com/webhook",
                event_types=["session.completed"],
                signing_secret_ciphertext=await cipher.encrypt("whsec_test"),
                signing_secret_key_name=cipher.key_name,
            )
        )
        await session.commit()

        dispatcher = CapturingDispatcher()
        webhook_service = AgentWebhookService(
            credential_cipher=cipher,
            dispatcher=dispatcher,
            session_factory=async_sessionmaker(engine, expire_on_commit=False),
        )
        message_service = MessageService(
            CostEventService(),
            lifecycle_webhook_service=webhook_service,
        )
        created = await message_service.send_session_events(
            session,
            session_id="sess_123",
            principal_id="org_123",
            events=[UserMessageEventRequest(content=[{"type": "text", "text": "go"}])],
        )
        message_id = created[0].message_id
        assert message_id is not None
        rollback_calls = 0
        original_rollback = session.rollback

        async def tracked_rollback() -> None:
            nonlocal rollback_calls
            rollback_calls += 1
            await original_rollback()

        session.rollback = tracked_rollback  # type: ignore[method-assign]
        await message_service.complete_processed_message(
            session,
            session_id="sess_123",
            message_id=message_id,
            result=MessageProcessingResult(status="completed"),
        )

        assert rollback_calls == 0
        assert len(dispatcher.posts) == 1
        post = dispatcher.posts[0]
        assert post["webhook_url"] == "https://example.com/webhook"
        assert post["signing_secret"] == "whsec_test"
        payload = post["payload"]
        assert payload["id"].startswith("evt_")
        assert payload["type"] == "session.completed"
        assert payload["data"] == {
            "session_id": "sess_123",
            "batch_id": None,
            "agent_id": "agt_123",
            "version_id": "ver_123",
            "llm_id": None,
            "status": "completed",
            "last_message_status": "completed",
            "metadata": {"managed_run_id": "run_123", "kind": "tester"},
        }
    finally:
        await session.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_session_lifecycle_webhook_failure_does_not_block_batch_terminal_processing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _no_sleep(_delay: float) -> None:
        return None

    monkeypatch.setattr(webhooks_module.asyncio, "sleep", _no_sleep)
    session, engine = await build_session()
    try:
        session_record = await seed_session(session)
        session_record.metadata_json = {}
        now = datetime.now(timezone.utc)
        session.add_all(
            [
                SessionBatch(
                    id="batch_123",
                    organization_id="org_123",
                    idempotency_key=None,
                    status=SessionBatchStatus.RUNNING.value,
                    created_by_user_id="usr_123",
                    created_at=now,
                ),
                SessionBatchItem(
                    id="bitem_123",
                    batch_id="batch_123",
                    item_index=0,
                    session_id="sess_123",
                    agent_id="agt_123",
                    version_id="ver_123",
                    llm_id=None,
                    metadata_json={"managed_run_id": "item_metadata"},
                    status=SessionBatchStatus.RUNNING.value,
                    created_at=now,
                ),
            ]
        )
        cipher = InsecureTestCredentialCipher()
        session.add(
            AgentWebhook(
                agent_id="agt_123",
                webhook_url="https://example.com/webhook",
                event_types=["session.completed", "batch.completed"],
                signing_secret_ciphertext=await cipher.encrypt("whsec_test"),
                signing_secret_key_name=cipher.key_name,
            )
        )
        await session.commit()

        class SessionLifecycleFailingDispatcher(CapturingDispatcher):
            async def post_json(
                self,
                *,
                webhook_url: str,
                payload: dict[str, object],
                signing_secret: str,
            ) -> None:
                await super().post_json(
                    webhook_url=webhook_url,
                    payload=payload,
                    signing_secret=signing_secret,
                )
                if payload["type"] == "session.completed":
                    raise RuntimeError("session webhook down")

        dispatcher = SessionLifecycleFailingDispatcher()
        webhook_service = AgentWebhookService(
            credential_cipher=cipher,
            dispatcher=dispatcher,
            session_factory=async_sessionmaker(engine, expire_on_commit=False),
        )
        message_service = MessageService(
            CostEventService(),
            lifecycle_webhook_service=webhook_service,
        )
        created = await message_service.send_session_events(
            session,
            session_id="sess_123",
            principal_id="org_123",
            events=[UserMessageEventRequest(content=[{"type": "text", "text": "go"}])],
        )
        message_id = created[0].message_id
        assert message_id is not None

        await message_service.complete_processed_message(
            session,
            session_id="sess_123",
            message_id=message_id,
            result=MessageProcessingResult(status="completed"),
        )

        batch = await session.get(SessionBatch, "batch_123")
        assert batch is not None
        assert batch.status == SessionBatchStatus.COMPLETED.value
        payload_types = [post["payload"]["type"] for post in dispatcher.posts]
        assert payload_types == [
            "session.completed",
            "session.completed",
            "session.completed",
            "batch.completed",
        ]
        batch_payload = dispatcher.posts[-1]["payload"]
        assert batch_payload["data"]["batch_id"] == "batch_123"
        assert batch_payload["data"]["status"] == "completed"
        assert batch_payload["data"]["sessions"][0]["metadata"] == {}
    finally:
        await session.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_record_delivery_failed_persists_diagnostic_event() -> None:
    session, engine = await build_session()
    try:
        await seed_session(session)
        message_service = _build_message_service(
            async_sessionmaker(engine, expire_on_commit=False)
        )
        message_id = await seed_waiting_tool_call(session, message_service)
        service = AgentWebhookService(
            credential_cipher=InsecureTestCredentialCipher(),
            dispatcher=CapturingDispatcher(),
            session_factory=async_sessionmaker(engine, expire_on_commit=False),
        )

        record = await service.record_delivery_failed(
            session,
            session_id="sess_123",
            message_id=message_id,
            tool_call_id="call_ext_1",
            error="HTTP 500",
        )

        assert record.event_type == "webhook.delivery_failed"
        assert record.data == {
            "delivery_id": f"sess_123:{message_id}:call_ext_1",
            "tool_call_id": "call_ext_1",
            "tool_name": "repo_search",
            "error": "HTTP 500",
        }
        persisted = await session.get(SessionEvent, record.event_id)
        assert persisted is not None
    finally:
        await session.close()
        await engine.dispose()


def test_message_event_canonicalization_helpers_cover_legacy_shapes() -> None:
    assert MessageService._canonicalize_event(
        "tool.call_timed_out",
        {"tool_call_id": "call_1"},
    ) == (
        "tool.call_failed",
        {"tool_call_id": "call_1", "is_error": True, "reason": "timeout"},
        "platform",
        "tool",
    )
    assert MessageService._canonicalize_event(
        "webhook.delivery_failed",
        {"error": "HTTP 500"},
    ) == (
        "webhook.delivery_failed",
        {"error": "HTTP 500"},
        "webhook",
        "webhook",
    )
    assert MessageService._canonicalize_event(
        "user.message",
        {"content": []},
    ) == ("user.message", {"content": []}, "user", "user")
    assert MessageService._canonicalize_event(
        "session.status_changed",
        {"to": "idle"},
    ) == (
        "session.status_changed",
        {"to": "idle"},
        "platform",
        "system",
    )
    assert MessageService._canonicalize_event("unknown", {}) is None

    assert messages_module._canonicalize_pi_event(
        "pi.message_end",
        {"message": {"role": "assistant", "content": [{"type": "text"}]}},
    ) == (
        "assistant.message_completed",
        {"content": [{"type": "text"}]},
        "pi",
        "assistant",
    )
    assert (
        messages_module._canonicalize_pi_event(
            "pi.message_end",
            {
                "message": {
                    "role": "toolResult",
                    "toolCallId": "call_1",
                    "isError": True,
                }
            },
        )[0]
        == "tool.call_failed"
    )
    assert messages_module._canonicalize_pi_event(
        "pi.tool_execution_end",
        {"toolCallId": "call_1", "toolName": "read", "result": "ok"},
    ) == (
        "tool.call_completed",
        {
            "tool_call_id": "call_1",
            "tool_name": "read",
            "result": "ok",
            "is_error": False,
        },
        "pi",
        "tool",
    )
    assert messages_module._canonicalize_pi_event(
        "pi.agent_end",
        {
            "messages": [
                "ignore",
                {"role": "tool", "content": []},
                {"role": "assistant", "content": [{"type": "text", "text": "done"}]},
            ]
        },
    ) == (
        "assistant.message_completed",
        {"content": [{"type": "text", "text": "done"}]},
        "pi",
        "assistant",
    )

    assistant_key = messages_module._default_dedup_key(
        session_id="sess_123",
        message_id="msg_123",
        event_type="assistant.message_completed",
        data={"content": [{"type": "text", "text": "done"}]},
    )
    result_key = messages_module._default_dedup_key(
        session_id="sess_123",
        message_id="msg_123",
        event_type="tool.result_submitted",
        data={"result": {"ok": True}},
    )
    assert assistant_key is not None
    assert assistant_key.startswith("assistant.message_completed:sess_123:msg_123:")
    assert result_key is not None
    assert result_key.startswith("tool.result_submitted:sess_123:msg_123:")
