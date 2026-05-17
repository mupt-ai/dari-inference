from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal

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
