from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from agent_host.application import MessageService, SessionExecutionService
from agent_host.contracts import SessionTurnResult
from agent_host.db import (
    Agent,
    Message,
    Session,
    SessionEvent,
    User,
    Version,
    Organization,
    build_async_session_factory,
    metadata,
)
from agent_host.domain import MessageStatus, SessionStatus
from app.activities import (
    SessionWorkflowActivities,
    TURN_RUNNER_NOT_IMPLEMENTED_MESSAGE,
)


@pytest.fixture
async def session_factory() -> async_sessionmaker[AsyncSession]:
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
    )
    async with engine.begin() as connection:
        await connection.run_sync(metadata.create_all)

    factory = build_async_session_factory(engine)
    try:
        yield factory
    finally:
        await engine.dispose()


async def _seed_session_context(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    session_status: SessionStatus = SessionStatus.IDLE,
    message_statuses: tuple[MessageStatus, ...] = (),
    manifest_json: dict[str, object] | None = None,
    runtime_metadata_json: dict[str, object] | None = None,
) -> dict[str, object]:
    async with session_factory() as session:
        user = User(
            id="user_123",
            supabase_user_id="sup_user_123",
            email="user@example.test",
            display_name="User",
        )
        organization = Organization(
            id="org_123",
            name="Test Org",
            slug="test-org",
            created_by_user_id=user.id,
            personal_owner_user_id=None,
        )
        agent = Agent(
            id="agt_123",
            name="support-agent",
            organization_id=organization.id,
            active_version_id=None,
        )
        version = Version(
            id="ver_123",
            agent_id=agent.id,
            source_snapshot_id=None,
            manifest_json=manifest_json or {"harness": "opencode"},
            source_bundle_key="bundles/agent.tar.gz",
            source_metadata=None,
            runtime_metadata_json=runtime_metadata_json
            or {"prepared_ref": "template-123"},
            created_by_api_key_id=None,
        )
        session_record = Session(
            id="sess_123",
            organization_id=organization.id,
            agent_id=agent.id,
            version_id=version.id,
            status=session_status.value,
            last_message_id=None,
            last_message_status=None,
        )
        agent.active_version_id = version.id
        session.add_all([user, organization, agent, version, session_record])
        await session.flush()

        now = datetime.now(tz=UTC)
        messages: list[Message] = []
        for index, status in enumerate(message_statuses, start=1):
            message = Message(
                id=f"msg_{index}",
                session_id=session_record.id,
                sequence_number=index,
                parts=[{"type": "text", "text": f"message {index}"}],
                message_metadata=None,
                status=status.value,
                attempt=1,
                output=None,
                created_at=now + timedelta(seconds=index),
                completed_at=None,
            )
            session.add(message)
            messages.append(message)

        await session.flush()
        if messages:
            session_record.last_message_id = messages[-1].id
            session_record.last_message_status = messages[-1].status

        await session.commit()
        return {
            "session_id": session_record.id,
            "version_id": version.id,
            "message_ids": [message.id for message in messages],
        }


def _build_activities(
    session_factory: async_sessionmaker[AsyncSession],
) -> SessionWorkflowActivities:
    return SessionWorkflowActivities(
        execution_service=SessionExecutionService(
            session_factory,
            message_service=MessageService(),
        ),
    )


@pytest.mark.asyncio
async def test_claim_next_queued_message_claims_oldest_message(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    seeded = await _seed_session_context(
        session_factory,
        message_statuses=(MessageStatus.QUEUED, MessageStatus.QUEUED),
    )
    activities = _build_activities(session_factory)

    claimed = await activities.claim_next_queued_message(seeded["session_id"])

    assert claimed is not None
    assert claimed.message_id == "msg_1"
    assert claimed.session_id == seeded["session_id"]

    async with session_factory() as session:
        first = await session.get(Message, "msg_1")
        second = await session.get(Message, "msg_2")
        session_record = await session.get(Session, seeded["session_id"])

    assert first is not None and first.status == MessageStatus.RUNNING.value
    assert second is not None and second.status == MessageStatus.QUEUED.value
    assert session_record is not None
    assert session_record.status == SessionStatus.RUNNING.value


@pytest.mark.asyncio
async def test_claim_next_queued_message_marks_session_idle_when_queue_is_empty(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    seeded = await _seed_session_context(
        session_factory,
        session_status=SessionStatus.RUNNING,
    )
    activities = _build_activities(session_factory)

    claimed = await activities.claim_next_queued_message(seeded["session_id"])

    assert claimed is None

    async with session_factory() as session:
        session_record = await session.get(Session, seeded["session_id"])

    assert session_record is not None
    assert session_record.status == SessionStatus.IDLE.value


@pytest.mark.asyncio
async def test_prepare_session_execution_returns_pinned_version_refs(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    seeded = await _seed_session_context(
        session_factory,
        runtime_metadata_json={"prepared_ref": "e2b-template-123"},
    )
    activities = _build_activities(session_factory)

    prepared = await activities.prepare_session_execution(
        seeded["session_id"],
        "msg_1",
    )

    assert prepared.session_id == seeded["session_id"]
    assert prepared.message_id == "msg_1"
    assert prepared.version_id == seeded["version_id"]
    assert prepared.manifest_json == {"harness": "opencode"}
    assert prepared.runtime_metadata_json == {"prepared_ref": "e2b-template-123"}


@pytest.mark.asyncio
async def test_prepare_session_execution_rejects_unknown_session(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    activities = _build_activities(session_factory)

    with pytest.raises(RuntimeError, match="Unknown session 'sess_missing'"):
        await activities.prepare_session_execution("sess_missing", "msg_1")


@pytest.mark.asyncio
async def test_run_turn_stub_returns_fixed_failed_result(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    activities = _build_activities(session_factory)

    result = await activities.run_turn_stub(
        await activities.prepare_session_execution(
            (await _seed_session_context(session_factory))["session_id"],
            "msg_1",
        )
    )

    assert result == SessionTurnResult(
        status="failed",
        output={
            "error": {
                "message": TURN_RUNNER_NOT_IMPLEMENTED_MESSAGE,
            }
        },
    )


@pytest.mark.asyncio
async def test_complete_processed_message_persists_terminal_state_and_session_idle(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    seeded = await _seed_session_context(
        session_factory,
        session_status=SessionStatus.RUNNING,
        message_statuses=(MessageStatus.RUNNING,),
    )
    activities = _build_activities(session_factory)

    completed = await activities.complete_processed_message(
        seeded["session_id"],
        "msg_1",
        SessionTurnResult(
            status="failed",
            output={"error": {"message": "missing runtime refs"}},
        ),
    )

    assert completed.status is MessageStatus.FAILED
    assert completed.output == {"error": {"message": "missing runtime refs"}}

    async with session_factory() as session:
        message = await session.get(Message, "msg_1")
        session_record = await session.get(Session, seeded["session_id"])
        result = await session.execute(
            select(SessionEvent.event_type)
            .where(SessionEvent.session_id == seeded["session_id"])
            .order_by(SessionEvent.sequence_number.asc())
        )
        event_types = list(result.scalars())

    assert message is not None
    assert message.status == MessageStatus.FAILED.value
    assert message.output == {"error": {"message": "missing runtime refs"}}
    assert session_record is not None
    assert session_record.status == SessionStatus.IDLE.value
    assert session_record.last_message_status == MessageStatus.FAILED.value
    assert event_types == ["message.failed", "session.status_idle"]
