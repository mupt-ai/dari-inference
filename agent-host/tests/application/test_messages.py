from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

import pytest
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
    CostEventService,
    MessageEventSpec,
    MessageProcessingResult,
    MessageService,
    OrganizationCreditExhaustedError,
    SessionAccessError,
    SessionNotFoundError,
)
from agent_host.contracts import UserMessageEventRequest
from agent_host.db import (
    Agent,
    CostEvent,
    Message,
    Organization,
    OrganizationCreditGrant,
    OrganizationMembership,
    Session,
    SessionEvent,
    User,
    Version,
    metadata,
)
from agent_host.domain import MessageStatus, OrganizationRole, SessionStatus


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


@pytest.mark.asyncio
async def test_send_session_events_persists_fifo_sequence_numbers() -> None:
    session, engine = await build_session()
    await seed_session(session)
    service = MessageService(CostEventService())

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

    assert [event.event_id for event in first] == ["evt_1"]
    assert [event.event_id for event in second] == ["evt_4"]
    assert [message.sequence_number for message in messages] == [1, 2]
    assert [message.status for message in messages] == ["queued", "queued"]
    assert session_record is not None
    assert session_record.status == SessionStatus.RUNNING.value
    assert session_record.last_message_id == messages[1].id
    assert session_record.last_message_status == MessageStatus.QUEUED.value
    assert [event.event_type for event in events] == [
        "user.message",
        "session.status_running",
        "message.status",
        "user.message",
        "message.status",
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
async def test_send_session_events_rejects_non_owner() -> None:
    session, engine = await build_session()
    await seed_session(session)
    service = MessageService(CostEventService())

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
    service = MessageService(CostEventService())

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
    service = MessageService(CostEventService())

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
    service = MessageService(CostEventService())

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
    service = MessageService(CostEventService())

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
                    event_type="message.log.delta",
                    data={"stream": "stdout", "chunk": "processing\n"},
                ),
                MessageEventSpec(
                    event_type="message.output.delta",
                    data={"type": "text_delta", "text": "done"},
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
        "evt_3",
        "evt_4",
        "evt_5",
        "evt_6",
        "evt_7",
    ]
    assert [event.event_type for event in message_snapshot.events] == [
        "message.status",
        "message.status",
        "message.log.delta",
        "message.output.delta",
        "message.completed",
    ]
    assert [event.event_type for event in session_events] == [
        "user.message",
        "session.status_running",
        "message.status",
        "message.status",
        "message.log.delta",
        "message.output.delta",
        "message.completed",
        "session.status_idle",
    ]
    assert session_record is not None
    assert session_record.status == SessionStatus.IDLE.value
    assert session_record.last_message_status == MessageStatus.COMPLETED.value

    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_start_next_queued_message_returns_existing_running_message_idempotently() -> (
    None
):
    session, engine = await build_session()
    await seed_session(session)
    service = MessageService(CostEventService())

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
    assert [event.event_type for event in events].count("message.status") == 2

    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_complete_processed_message_is_idempotent_for_terminal_message() -> None:
    session, engine = await build_session()
    await seed_session(session)
    service = MessageService(CostEventService())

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
                event_type="message.output.delta",
                data={"type": "text_delta", "text": "done"},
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
        "session.status_running",
        "message.status",
        "message.status",
        "message.output.delta",
        "message.completed",
        "session.status_idle",
    ]

    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_append_processing_events_persists_non_terminal_events() -> None:
    session, engine = await build_session()
    await seed_session(session)
    service = MessageService(CostEventService())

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
                event_type="assistant.turn.start",
                data={},
            ),
            MessageEventSpec(
                event_type="tool.call.prepared",
                data={"tool_call_id": "tool_1", "tool_name": "read"},
            ),
        ),
    )

    assert [event.event_type for event in appended] == [
        "assistant.turn.start",
        "tool.call.prepared",
    ]

    message_snapshot = await service.get_message_event_snapshot(
        session,
        message_id=message_id,
        principal_id="org_123",
    )
    assert [event.event_type for event in message_snapshot.events] == [
        "message.status",
        "message.status",
        "assistant.turn.start",
        "tool.call.prepared",
    ]

    await session.close()
    await engine.dispose()
