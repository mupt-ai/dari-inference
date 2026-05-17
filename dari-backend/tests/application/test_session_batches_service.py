from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool

from agent_host.application import UserInputError
from agent_host.application.session_batches import (
    SessionBatchService,
    _count_entries,
    _derive_batch_status_from_entries,
    _session_to_batch_item_status,
)
from agent_host.contracts import (
    CreateSessionBatchPayload,
    SessionBatchSessionBody,
    SessionResponseBody,
)
from agent_host.db import (
    Agent,
    Message,
    Organization,
    Session,
    SessionBatch,
    User,
    Version,
    metadata,
)
from agent_host.domain import MessageStatus, SessionBatchStatus
from agent_host.domain.sessions import SessionStatus


async def _build_session_factory() -> tuple[
    AsyncEngine, async_sessionmaker[AsyncSession]
]:
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
    )
    async with engine.begin() as connection:
        await connection.run_sync(metadata.create_all)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


async def _seed_batch_org(session: AsyncSession) -> None:
    now = datetime.now(tz=UTC)
    user = User(
        id="usr_batch",
        supabase_user_id="sup_batch",
        email="batch@example.test",
        display_name="Batch",
        created_at=now,
    )
    organization = Organization(
        id="org_batch",
        name="Batch Org",
        slug="batch-org",
        created_by_user_id=user.id,
        created_at=now,
    )
    agent = Agent(
        id="agt_batch",
        name="batch-agent",
        organization_id=organization.id,
        active_version_id=None,
        created_at=now,
    )
    version = Version(
        id="ver_batch",
        agent_id=agent.id,
        source_snapshot_id=None,
        manifest_json={"name": "batch-agent", "entrypoint": "src/agent.ts:agent"},
        source_bundle_key="source-bundles/ver_batch.tar.gz",
        source_metadata=None,
        runtime_metadata_json=None,
        created_at=now,
    )
    session.add_all([user, organization, agent, version])
    await session.flush()
    agent.active_version_id = version.id
    await session.commit()


class _FakeSessionService:
    def __init__(self) -> None:
        self.created: list[str] = []

    async def create_session(self, *, session: AsyncSession, **kwargs: object):
        agent_id = str(kwargs["agent_id"])
        if agent_id == "agt_bad":
            raise UserInputError("bad batch item")
        session_id = f"sess_batch_{len(self.created)}"
        created_at = datetime.now(tz=UTC)
        record = Session(
            id=session_id,
            organization_id=str(kwargs["principal_id"]),
            agent_id=agent_id,
            version_id=str(kwargs["version_id"] or "ver_batch"),
            llm_id=kwargs["llm_id"],  # type: ignore[arg-type]
            metadata_json=dict(kwargs["metadata"] or {}),  # type: ignore[arg-type]
            internet_access=False,
            status=SessionStatus.IDLE.value,
            created_by_user_id=kwargs["user_id"],  # type: ignore[arg-type]
            created_at=created_at,
        )
        session.add(record)
        await session.commit()
        self.created.append(session_id)
        return SessionResponseBody(
            id=session_id,
            agent_id=record.agent_id,
            version_id=record.version_id,
            llm_id=record.llm_id,
            internet_access=record.internet_access,
            status=SessionStatus.IDLE,
            created_at=created_at,
            metadata=dict(record.metadata_json or {}),
        )


class _FakeMessageService:
    def __init__(self) -> None:
        self.sent: list[str] = []

    async def send_session_events(self, session: AsyncSession, **kwargs: object):
        session_id = str(kwargs["session_id"])
        record = await session.get(Session, session_id)
        assert record is not None
        message = Message(
            id=f"msg_{session_id}",
            session_id=session_id,
            sequence_number=1,
            parts=[{"type": "text", "text": "queued"}],
            message_metadata=None,
            status=MessageStatus.QUEUED.value,
            attempt=1,
            output=None,
            created_at=datetime.now(tz=UTC),
            completed_at=None,
        )
        session.add(message)
        record.last_message_id = message.id
        record.last_message_status = message.status
        await session.commit()
        self.sent.append(session_id)
        return []


class _CapturingLifecycleWebhook:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.batch_ids: list[str] = []

    async def deliver_batch_lifecycle_event(
        self,
        session: AsyncSession,
        *,
        batch_id: str,
    ) -> None:
        del session
        self.batch_ids.append(batch_id)
        if self.fail:
            raise RuntimeError("webhook down")


def _service(
    *,
    lifecycle: _CapturingLifecycleWebhook | None = None,
) -> SessionBatchService:
    return SessionBatchService(
        session_service=_FakeSessionService(),  # type: ignore[arg-type]
        message_service=_FakeMessageService(),  # type: ignore[arg-type]
        lifecycle_webhook_service=lifecycle,
    )


def _payload(*agent_ids: str, idempotency_key: str | None = None):
    return CreateSessionBatchPayload(
        idempotency_key=idempotency_key,
        items=[
            {
                "agent_id": agent_id,
                "version_id": "ver_batch",
                "llm_id": "fast",
                "metadata": {"index": str(index)},
                "message": {"content": [{"type": "text", "text": "go"}]},
            }
            for index, agent_id in enumerate(agent_ids)
        ],
    )


@pytest.mark.asyncio
async def test_session_batch_service_success_replay_and_status_paths() -> None:
    engine, session_factory = await _build_session_factory()
    lifecycle = _CapturingLifecycleWebhook()
    try:
        async with session_factory() as session:
            await _seed_batch_org(session)
            service = _service(lifecycle=lifecycle)

            outcome = await service.create_batch(
                session,
                _payload("agt_batch", "agt_batch", idempotency_key="batch-1"),
                principal_id="org_batch",
                user_id="usr_batch",
            )
            replay = await service.create_batch(
                session,
                _payload("agt_batch", "agt_batch", idempotency_key="batch-1"),
                principal_id="org_batch",
                user_id="usr_batch",
            )
            fetched = await service.get_batch(
                session,
                outcome.response.batch_id,
                principal_id="org_batch",
            )

        assert outcome.response.status == SessionBatchStatus.QUEUED
        assert [item.index for item in outcome.response.sessions] == [0, 1]
        assert [item.metadata["index"] for item in outcome.response.sessions] == [
            "0",
            "1",
        ]
        assert replay.sessions_to_start == ()
        assert replay.response.batch_id == outcome.response.batch_id
        assert fetched.counts.queued == 2
        assert lifecycle.batch_ids == []
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_session_batch_service_failure_lifecycle_and_helper_edges() -> None:
    engine, session_factory = await _build_session_factory()
    lifecycle = _CapturingLifecycleWebhook(fail=True)
    try:
        async with session_factory() as session:
            await _seed_batch_org(session)
            service = _service(lifecycle=lifecycle)

            outcome = await service.create_batch(
                session,
                _payload("agt_bad"),
                principal_id="org_batch",
                user_id="usr_batch",
            )
            assert outcome.response.status == SessionBatchStatus.FAILED
            assert outcome.response.sessions[0].error == "bad batch item"
            assert lifecycle.batch_ids == [outcome.response.batch_id]

            with pytest.raises(RuntimeError, match="missing"):
                await service._require_batch_item(
                    session,
                    batch_id=outcome.response.batch_id,
                    index=99,
                )
            with pytest.raises(Exception, match="Unknown session batch"):
                await service.get_batch(
                    session,
                    "batch_missing",
                    principal_id="org_batch",
                )
            with pytest.raises(Exception, match="cannot access"):
                await service.get_batch(
                    session,
                    outcome.response.batch_id,
                    principal_id="org_other",
                )

            await service._deliver_terminal_batch_lifecycle_event(
                session,
                batch_id=outcome.response.batch_id,
                batch_status=SessionBatchStatus.RUNNING.value,
            )

            missing_item_batch = SessionBatch(
                id="batch_missing_item",
                organization_id="org_batch",
                idempotency_key=None,
                status=SessionBatchStatus.QUEUED.value,
                created_by_user_id="usr_batch",
                created_at=datetime.now(tz=UTC),
            )
            session.add(missing_item_batch)
            await session.commit()
            await service._create_session_for_batch_item(
                session,
                batch_id=missing_item_batch.id,
                index=0,
                item=_payload("agt_bad").items[0],
                principal_id="org_batch",
                user_id="usr_batch",
                sessions_to_start=[],
            )
            created_item = await service._require_batch_item(
                session,
                batch_id=missing_item_batch.id,
                index=0,
            )

        assert created_item.status == SessionBatchStatus.FAILED.value
        assert _derive_batch_status_from_entries([]) == SessionBatchStatus.QUEUED.value
        entries = [
            SessionBatchSessionBody(
                index=0,
                agent_id="agt",
                status=SessionBatchStatus.QUEUED,
            ),
            SessionBatchSessionBody(
                index=1,
                agent_id="agt",
                status=SessionBatchStatus.RUNNING,
            ),
        ]
        assert _derive_batch_status_from_entries(entries) == (
            SessionBatchStatus.RUNNING.value
        )
        counts = _count_entries(
            [
                *entries,
                SessionBatchSessionBody(
                    index=2,
                    agent_id="agt",
                    status=SessionBatchStatus.COMPLETED,
                ),
                SessionBatchSessionBody(
                    index=3,
                    agent_id="agt",
                    status=SessionBatchStatus.FAILED,
                ),
            ]
        )
        assert (counts.queued, counts.running, counts.completed, counts.failed) == (
            1,
            1,
            1,
            1,
        )
        running = Session(
            id="sess_running",
            organization_id="org_batch",
            agent_id="agt_batch",
            version_id="ver_batch",
            internet_access=False,
            status=SessionStatus.RUNNING.value,
            created_at=datetime.now(tz=UTC),
        )
        assert (
            _session_to_batch_item_status(running, MessageStatus.RUNNING.value)
            == SessionBatchStatus.RUNNING.value
        )
        assert (
            _session_to_batch_item_status(running, None)
            == SessionBatchStatus.RUNNING.value
        )
    finally:
        await engine.dispose()
