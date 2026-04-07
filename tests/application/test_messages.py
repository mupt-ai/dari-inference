from __future__ import annotations

from datetime import datetime, timezone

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
    MessageEventSpec,
    MessageProcessingResult,
    MessageService,
    SessionAccessError,
    SessionNotFoundError,
)
from agent_host.db import (
    Agent,
    Message,
    MessageEvent,
    Organization,
    OrganizationMembership,
    Session,
    User,
    Version,
    metadata,
)
from agent_host.domain import MessageStatus, OrganizationRole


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
        last_message_id=None,
        last_message_status=None,
        created_at=now,
    )
    session.add_all([user, organization, membership, agent, version, session_record])
    await session.commit()
    return session_record


@pytest.mark.asyncio
async def test_enqueue_message_persists_fifo_sequence_numbers() -> None:
    session, engine = await build_session()
    await seed_session(session)
    service = MessageService()

    first = await service.enqueue_message(
        session,
        session_id="sess_123",
        principal_id="org_123",
        parts=[{"type": "text", "text": "first"}],
        metadata={"ticket_id": "T-1"},
    )
    second = await service.enqueue_message(
        session,
        session_id="sess_123",
        principal_id="org_123",
        parts=[{"type": "text", "text": "second"}],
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
                select(MessageEvent)
                .where(MessageEvent.session_id == "sess_123")
                .order_by(
                    MessageEvent.message_id.asc(),
                    MessageEvent.sequence_number.asc(),
                )
            )
        ).scalars()
    )

    assert first.sequence_number == 1
    assert second.sequence_number == 2
    assert [message.sequence_number for message in messages] == [1, 2]
    assert [message.status for message in messages] == ["queued", "queued"]
    assert session_record is not None
    assert session_record.last_message_id == second.id
    assert session_record.last_message_status == MessageStatus.QUEUED.value
    assert [event.event_type for event in events] == [
        "message.status",
        "message.status",
    ]
    assert [event.data["status"] for event in events] == ["queued", "queued"]

    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_enqueue_message_rejects_non_owner() -> None:
    session, engine = await build_session()
    await seed_session(session)
    service = MessageService()

    with pytest.raises(SessionAccessError):
        await service.enqueue_message(
            session,
            session_id="sess_123",
            principal_id="org_other",
            parts=[{"type": "text", "text": "hello"}],
        )

    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_enqueue_message_rejects_unknown_session() -> None:
    session, engine = await build_session()
    service = MessageService()

    with pytest.raises(SessionNotFoundError):
        await service.enqueue_message(
            session,
            session_id="sess_missing",
            principal_id="org_123",
            parts=[{"type": "text", "text": "hello"}],
        )

    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_send_message_sync_persists_ordered_message_events() -> None:
    session, engine = await build_session()
    await seed_session(session)
    service = MessageService()

    async def fake_processor(_message) -> MessageProcessingResult:  # noqa: ANN001
        return MessageProcessingResult(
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
        )

    response = await service.send_message_sync(
        session,
        session_id="sess_123",
        principal_id="org_123",
        parts=[{"type": "text", "text": "hello"}],
        processor=fake_processor,
    )
    events = await service.list_message_events(
        session,
        session_id="sess_123",
        message_id=response.id,
        principal_id="org_123",
    )

    assert response.status == MessageStatus.COMPLETED
    assert [event.event_id for event in events] == [
        "evt_1",
        "evt_2",
        "evt_3",
        "evt_4",
        "evt_5",
    ]
    assert [event.event_type for event in events] == [
        "message.status",
        "message.status",
        "message.log.delta",
        "message.output.delta",
        "message.completed",
    ]
    assert events[0].data["status"] == "queued"
    assert events[1].data["status"] == "running"
    assert events[2].data == {"stream": "stdout", "chunk": "processing\n"}
    assert events[3].data == {"type": "text_delta", "text": "done"}
    assert events[4].data["status"] == "completed"
    assert events[4].data["id"] == response.id

    await session.close()
    await engine.dispose()
