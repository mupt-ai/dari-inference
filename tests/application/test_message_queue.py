from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from sqlalchemy.ext.asyncio import create_async_engine

from agent_host.application import (
    AgentPublishingService,
    MessageProcessingResult,
    MessageQueueService,
    SessionService,
    SourceSnapshotService,
)
from agent_host.contracts import CreateAgentRequest, CreateSourceSnapshotRequest
from agent_host.db import Message, Session, SessionExecution, metadata
from agent_host.execution import InMemorySourceSnapshotObjectStore

LEASE_DURATION = timedelta(minutes=30)


@pytest.mark.asyncio
async def test_session_lease_allows_only_one_active_holder_and_can_resume(
    tmp_path: Path,
) -> None:
    session_factory, engine = await build_session_factory(tmp_path)
    queue_service = MessageQueueService()

    try:
        session_id = await create_session_id(session_factory)

        async with session_factory() as session:
            first_lease = await queue_service.try_acquire_session_lease(
                session,
                session_id=session_id,
            )
        assert first_lease is not None

        async with session_factory() as session:
            second_lease = await queue_service.try_acquire_session_lease(
                session,
                session_id=session_id,
            )
        assert second_lease is None

        async with session_factory() as session:
            await queue_service.release_session_lease(
                session,
                session_id=session_id,
                lease_token=first_lease,
            )

        async with session_factory() as session:
            resumed_lease = await queue_service.try_acquire_session_lease(
                session,
                session_id=session_id,
            )
        assert resumed_lease is not None
        assert resumed_lease != first_lease
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_process_session_queue_runs_messages_in_order_and_releases_idle_session(
    tmp_path: Path,
) -> None:
    session_factory, engine = await build_session_factory(tmp_path)
    queue_service = MessageQueueService()

    try:
        session_id = await create_session_id(session_factory)
        processed_sequences: list[int] = []

        async with session_factory() as session:
            await queue_service.enqueue_message(
                session,
                session_id=session_id,
                parts=[{"type": "text", "text": "first"}],
            )
        async with session_factory() as session:
            await queue_service.enqueue_message(
                session,
                session_id=session_id,
                parts=[{"type": "text", "text": "second"}],
            )

        async def processor(work_item):
            processed_sequences.append(work_item.sequence_number)
            return MessageProcessingResult(
                status="completed",
                output={"sequence": work_item.sequence_number},
            )

        processed = await queue_service.process_session_queue(
            session_factory,
            session_id=session_id,
            processor=processor,
        )

        async with session_factory() as session:
            messages = list(
                (
                    await session.execute(
                        select(Message)
                        .where(Message.session_id == session_id)
                        .order_by(Message.sequence_number.asc())
                    )
                ).scalars()
            )
            execution = await session.get(SessionExecution, session_id)
            session_record = await session.get(Session, session_id)

        assert processed is True
        assert processed_sequences == [1, 2]
        assert [message.status for message in messages] == ["completed", "completed"]
        assert execution is not None
        assert execution.state == "idle"
        assert execution.lease_token is None
        assert session_record is not None
        assert session_record.last_message_id == messages[-1].id
        assert session_record.last_message_status == "completed"
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_processing_older_message_does_not_overwrite_latest_session_metadata(
    tmp_path: Path,
) -> None:
    session_factory, engine = await build_session_factory(tmp_path)
    queue_service = MessageQueueService()

    try:
        session_id = await create_session_id(session_factory)

        async with session_factory() as session:
            first = await queue_service.enqueue_message(
                session,
                session_id=session_id,
                parts=[{"type": "text", "text": "first"}],
            )
        async with session_factory() as session:
            second = await queue_service.enqueue_message(
                session,
                session_id=session_id,
                parts=[{"type": "text", "text": "second"}],
            )

        async with session_factory() as session:
            lease_token = await queue_service.try_acquire_session_lease(
                session,
                session_id=session_id,
            )
        assert lease_token is not None

        async with session_factory() as session:
            claimed = await queue_service._claim_next_queued_message(
                session,
                session_id=session_id,
                lease_token=lease_token,
                lease_duration=LEASE_DURATION,
            )
            await session.commit()
        assert claimed is not None
        assert claimed.id == first.id

        async with session_factory() as session:
            await queue_service._complete_message(
                session,
                session_id=session_id,
                message_id=first.id,
                lease_token=lease_token,
                status="completed",
                output={"ok": True},
                lease_duration=LEASE_DURATION,
            )
            await session.commit()

        async with session_factory() as session:
            session_record = await session.get(Session, session_id)
            second_message = await session.get(Message, second.id)

        assert session_record is not None
        assert second_message is not None
        assert session_record.last_message_id == second.id
        assert session_record.last_message_status == "queued"
        assert second_message.status == "queued"
    finally:
        await engine.dispose()


async def build_session_factory(
    tmp_path: Path,
) -> tuple[async_sessionmaker[AsyncSession], AsyncEngine]:
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'agent-host.db'}")
    async with engine.begin() as connection:
        await connection.run_sync(metadata.create_all)
    return async_sessionmaker(engine, expire_on_commit=False), engine


async def create_session_id(
    session_factory: async_sessionmaker[AsyncSession],
) -> str:
    store = InMemorySourceSnapshotObjectStore()
    source_snapshot_service = SourceSnapshotService(
        bucket="dev-bucket",
        object_store=store,
    )
    publishing_service = AgentPublishingService()
    session_service = SessionService()

    async with session_factory() as session:
        reserved = await source_snapshot_service.create_source_snapshot(
            session,
            CreateSourceSnapshotRequest(
                archive_sha256=(
                    "8d969eef6ecad3c29a3a629280e686cf0c3f5d5a86aff3ca12020c923adc6c92"
                ),
                size_bytes=6,
            ),
            principal_id="principal_123",
        )
        await store.upload_bytes(reserved.upload_url, b"123456")
        await source_snapshot_service.finalize_source_snapshot(
            session,
            reserved.source_snapshot_id,
            principal_id="principal_123",
        )
        created_agent = await publishing_service.create_agent(
            session,
            CreateAgentRequest(
                name="support-agent",
                source_snapshot_id=reserved.source_snapshot_id,
                manifest={"name": "support-agent", "entrypoint": "agent.py:agent"},
            ),
            principal_id="principal_123",
        )
        created_session = await session_service.create_session(
            session,
            created_agent.agent_id,
            principal_id="principal_123",
        )
    return created_session.id
