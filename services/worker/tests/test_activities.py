from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from agent_host.application import MessageService, SessionExecutionService
from agent_host.contracts import (
    PiHostRuntimeState,
    PiNormalizedAssistantEvent,
    PiPreparedProviderRequest,
    PiSandboxSession,
    PiSessionExecutionState,
    PiTurnResumeState,
    PiToolExecutionRequest,
    SessionTurnEvent,
    SessionTurnResult,
)
from agent_host.db import (
    Agent,
    Message,
    Organization,
    Session,
    SessionEvent,
    SessionSandbox,
    SessionRuntimeState,
    User,
    Version,
    build_async_session_factory,
    metadata,
)
from agent_host.domain import (
    ExecutionBackendProvider,
    MessageStatus,
    SessionSandboxStatus,
    SessionStatus,
    build_session_runtime_object_key,
)
from agent_host.execution import InMemoryObjectStore
from app.activities import SessionWorkflowActivities

_SESSION_FILE_TEXT = """{"type":"session","id":"pi_sess_123","timestamp":"2026-01-01T00:00:00.000Z","cwd":"/workspace"}"""


@dataclass(slots=True)
class FakeBoundaryResult:
    state: PiSessionExecutionState
    session_file_text: str | None
    events: tuple[SessionTurnEvent, ...] = ()
    provider_request_payload: object | None = None


class FakePiSessionRunner:
    def __init__(self) -> None:
        self.initialize_calls: list[object] = []
        self.close_calls: list[PiSandboxSession] = []
        self.step_calls: list[PiSessionExecutionState] = []
        self.tool_calls: list[PiSessionExecutionState] = []

    async def initialize_execution(  # noqa: ANN001
        self,
        prepared,
        sandbox_session=None,
        session_file_text=None,
    ):
        self.initialize_calls.append((prepared, sandbox_session, session_file_text))
        return FakeBoundaryResult(
            state=_build_state(next_command_type="prepare_prompt"),
            session_file_text=_SESSION_FILE_TEXT,
        )

    async def run_step(  # noqa: ANN001
        self,
        state: PiSessionExecutionState,
        session_file_text=None,
    ):
        self.step_calls.append((state, session_file_text))
        return FakeBoundaryResult(
            state=_build_state(
                next_command_type="run_post_turn_effects",
                terminal_turn_result=SessionTurnResult(
                    status="completed",
                    output={"parts": [{"type": "text", "text": "done"}]},
                ),
            ),
            session_file_text=_SESSION_FILE_TEXT
            + '\n{"type":"message","id":"entry_1"}',
            events=(
                SessionTurnEvent(
                    event_type="assistant.turn.start",
                    data={},
                ),
                SessionTurnEvent(
                    event_type="tool.call.prepared",
                    data={"tool_call_id": "tool_1", "tool_name": "read"},
                ),
            ),
        )

    async def execute_tool_call(  # noqa: ANN001
        self,
        state: PiSessionExecutionState,
        session_file_text=None,
    ):
        self.tool_calls.append((state, session_file_text))
        return FakeBoundaryResult(
            state=_build_state(
                next_command_type="complete_tool_call",
                pi_next_command_json={
                    "type": "complete_tool_call",
                    "toolCallId": "tool_1",
                    "result": {"content": [{"type": "text", "text": "echo"}]},
                    "isError": False,
                },
            ),
            session_file_text=_SESSION_FILE_TEXT
            + '\n{"type":"message","id":"entry_tool"}',
        )

    async def close_execution(self, sandbox_session: PiSandboxSession) -> None:
        self.close_calls.append(sandbox_session)


class FakePiOpenAIResponsesExecutor:
    def __init__(self) -> None:
        self.calls: list[PiSessionExecutionState] = []

    async def complete_provider_response(
        self,
        state: PiSessionExecutionState,
    ) -> PiSessionExecutionState:
        self.calls.append(state)
        return _build_state(
            next_command_type="complete_provider_response",
            pending_provider_response_events=(
                PiNormalizedAssistantEvent(event_json={"type": "start"}),
                PiNormalizedAssistantEvent(
                    event_json={"type": "text_start", "contentIndex": 0}
                ),
                PiNormalizedAssistantEvent(
                    event_json={
                        "type": "text_delta",
                        "contentIndex": 0,
                        "delta": "hello",
                    }
                ),
                PiNormalizedAssistantEvent(
                    event_json={"type": "text_end", "contentIndex": 0}
                ),
                PiNormalizedAssistantEvent(
                    event_json={
                        "type": "done",
                        "reason": "stop",
                        "usage": {
                            "input": 1,
                            "output": 1,
                            "cacheRead": 0,
                            "cacheWrite": 0,
                            "totalTokens": 2,
                            "cost": {
                                "input": 0,
                                "output": 0,
                                "cacheRead": 0,
                                "cacheWrite": 0,
                                "total": 0,
                            },
                        },
                    }
                ),
            ),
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
    message_statuses: tuple[MessageStatus, ...] = (MessageStatus.QUEUED,),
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
            manifest_json=manifest_json or {"harness": "pi", "sdk": "pi"},
            source_bundle_key="bundles/agent.tar.gz",
            source_metadata=None,
            runtime_metadata_json=runtime_metadata_json
            or {"prepared_ref": "template-123"},
            execution_backend_id="execb_123",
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
                message_metadata={"message_index": index},
                status=status.value,
                attempt=index,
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
    *,
    pi_openai_responses_executor: FakePiOpenAIResponsesExecutor | None = None,
    pi_session_runner: FakePiSessionRunner | None = None,
    object_store: InMemoryObjectStore | None = None,
) -> SessionWorkflowActivities:
    resolved_object_store = object_store or InMemoryObjectStore()
    return SessionWorkflowActivities(
        execution_service=SessionExecutionService(
            session_factory,
            message_service=MessageService(),
            object_store=resolved_object_store,
            runtime_state_bucket="runtime-state-test",
        ),
        pi_openai_responses_executor=(
            pi_openai_responses_executor or FakePiOpenAIResponsesExecutor()
        ),
        pi_session_runner=pi_session_runner or FakePiSessionRunner(),
    )


def _build_state(
    *,
    next_command_type: str,
    pi_next_command_json: dict[str, object] | None = None,
    pending_tool_execution_requests: tuple[PiToolExecutionRequest, ...] = (),
    pending_provider_request: PiPreparedProviderRequest | None = None,
    pending_provider_response_events: tuple[PiNormalizedAssistantEvent, ...] = (),
    terminal_turn_result: SessionTurnResult | None = None,
) -> PiSessionExecutionState:
    return PiSessionExecutionState(
        session_id="sess_123",
        message_id="msg_1",
        attempt=1,
        host_runtime_state=PiHostRuntimeState(
            session_sandbox_id="ssbx_123",
        ),
        pi_turn_state=PiTurnResumeState(
            pi_loop_state_json={
                "phase": "awaiting_assistant",
                "terminalStatus": "running",
            },
            pi_next_command_json=pi_next_command_json or {"type": next_command_type},
            pending_tool_execution_requests=pending_tool_execution_requests,
            pending_provider_request=pending_provider_request,
            pending_provider_response_events=pending_provider_response_events,
        ),
        terminal_turn_result=terminal_turn_result,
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
        message_statuses=(),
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
    assert prepared.attempt == 1
    assert prepared.version_id == seeded["version_id"]
    assert prepared.manifest_json == {"harness": "pi", "sdk": "pi"}
    assert prepared.message_parts == [{"type": "text", "text": "message 1"}]
    assert prepared.message_metadata == {"message_index": 1}
    assert prepared.version_runtime_metadata_json == {
        "prepared_ref": "e2b-template-123"
    }
    assert prepared.execution_backend_id == "execb_123"
    assert prepared.session_sandbox_id is None


@pytest.mark.asyncio
async def test_prepare_session_execution_rejects_unknown_session(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    activities = _build_activities(session_factory)

    with pytest.raises(RuntimeError, match="Unknown session 'sess_missing'"):
        await activities.prepare_session_execution("sess_missing", "msg_1")


@pytest.mark.asyncio
async def test_prepare_session_execution_includes_existing_session_sandbox_id(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    seeded = await _seed_session_context(session_factory)
    async with session_factory() as session:
        session.add(
            SessionSandbox(
                id="ssbx_123",
                session_id=seeded["session_id"],
                version_id=seeded["version_id"],
                execution_backend_id="execb_123",
                prepared_runtime_ref_id=None,
                provider=ExecutionBackendProvider.E2B,
                status=SessionSandboxStatus.STOPPED,
                provider_handle_json={"sandbox_id": "sandbox_123"},
                metadata_json=None,
            )
        )
        await session.commit()

    activities = _build_activities(session_factory)

    prepared = await activities.prepare_session_execution(
        seeded["session_id"],
        "msg_1",
    )

    assert prepared.session_sandbox_id == "ssbx_123"


@pytest.mark.asyncio
async def test_initialize_pi_session_execution_delegates_to_runner(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    seeded = await _seed_session_context(session_factory)
    fake_runner = FakePiSessionRunner()
    object_store = InMemoryObjectStore()
    activities = _build_activities(
        session_factory,
        pi_session_runner=fake_runner,
        object_store=object_store,
    )
    prepared = await activities.prepare_session_execution(seeded["session_id"], "msg_1")

    state = await activities.initialize_pi_session_execution(prepared)

    assert fake_runner.initialize_calls == [(prepared, None, None)]
    assert state.pi_turn_state.pi_next_command_json == {"type": "prepare_prompt"}

    async with session_factory() as session:
        runtime_state = await session.get(SessionRuntimeState, seeded["session_id"])

    assert runtime_state is not None
    assert runtime_state.runtime_kind == "pi"
    assert runtime_state.session_file_bucket == "runtime-state-test"
    assert runtime_state.session_file_object_key == build_session_runtime_object_key(
        seeded["session_id"],
        "pi",
    )
    assert object_store._objects[
        (
            "runtime-state-test",
            build_session_runtime_object_key(seeded["session_id"], "pi"),
        )
    ] == _SESSION_FILE_TEXT.encode("utf-8")


@pytest.mark.asyncio
async def test_initialize_pi_session_execution_restores_existing_runtime_state(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    seeded = await _seed_session_context(session_factory)
    fake_runner = FakePiSessionRunner()
    object_store = InMemoryObjectStore()
    object_key = build_session_runtime_object_key(seeded["session_id"], "pi")
    await object_store.write_object(
        bucket="runtime-state-test",
        object_key=object_key,
        content_type="application/jsonl",
        payload=_SESSION_FILE_TEXT.encode("utf-8"),
    )
    async with session_factory() as session:
        session.add(
            SessionRuntimeState(
                session_id=seeded["session_id"],
                runtime_kind="pi",
                session_file_bucket="runtime-state-test",
                session_file_object_key=object_key,
            )
        )
        await session.commit()

    activities = _build_activities(
        session_factory,
        pi_session_runner=fake_runner,
        object_store=object_store,
    )
    prepared = await activities.prepare_session_execution(seeded["session_id"], "msg_1")

    await activities.initialize_pi_session_execution(prepared)

    assert fake_runner.initialize_calls == [(prepared, None, _SESSION_FILE_TEXT)]


@pytest.mark.asyncio
async def test_run_pi_step_delegates_to_runner(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    fake_runner = FakePiSessionRunner()
    object_store = InMemoryObjectStore()
    activities = _build_activities(
        session_factory,
        pi_session_runner=fake_runner,
        object_store=object_store,
    )
    await _seed_session_context(
        session_factory,
        session_status=SessionStatus.RUNNING,
        message_statuses=(MessageStatus.RUNNING,),
    )
    state = _build_state(next_command_type="run_assistant_turn")

    updated = await activities.run_pi_step(state)

    assert fake_runner.step_calls == [(state, None)]
    assert updated.terminal_turn_result == SessionTurnResult(
        status="completed",
        output={"parts": [{"type": "text", "text": "done"}]},
    )

    async with session_factory() as session:
        runtime_state = await session.get(SessionRuntimeState, "sess_123")
        result = await session.execute(
            select(SessionEvent.event_type)
            .where(SessionEvent.session_id == "sess_123")
            .order_by(SessionEvent.sequence_number.asc())
        )
        event_types = list(result.scalars())

    assert runtime_state is not None
    assert runtime_state.session_file_bucket == "runtime-state-test"
    assert event_types == ["assistant.turn.start", "tool.call.prepared"]
    assert object_store._objects[
        (
            "runtime-state-test",
            build_session_runtime_object_key("sess_123", "pi"),
        )
    ] == (_SESSION_FILE_TEXT + '\n{"type":"message","id":"entry_1"}').encode("utf-8")


@pytest.mark.asyncio
async def test_run_pi_step_uses_restored_session_file_text(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    fake_runner = FakePiSessionRunner()
    object_store = InMemoryObjectStore()
    object_key = build_session_runtime_object_key("sess_123", "pi")
    await object_store.write_object(
        bucket="runtime-state-test",
        object_key=object_key,
        content_type="application/jsonl",
        payload=_SESSION_FILE_TEXT.encode("utf-8"),
    )
    await _seed_session_context(
        session_factory,
        session_status=SessionStatus.RUNNING,
        message_statuses=(MessageStatus.RUNNING,),
    )
    async with session_factory() as session:
        session.add(
            SessionRuntimeState(
                session_id="sess_123",
                runtime_kind="pi",
                session_file_bucket="runtime-state-test",
                session_file_object_key=object_key,
            )
        )
        await session.commit()

    activities = _build_activities(
        session_factory,
        pi_session_runner=fake_runner,
        object_store=object_store,
    )
    state = _build_state(next_command_type="run_assistant_turn")

    await activities.run_pi_step(state)

    assert fake_runner.step_calls == [(state, _SESSION_FILE_TEXT)]


@pytest.mark.asyncio
async def test_run_pi_llm_call_delegates_to_executor(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    fake_executor = FakePiOpenAIResponsesExecutor()
    activities = _build_activities(
        session_factory,
        pi_openai_responses_executor=fake_executor,
    )
    await _seed_session_context(
        session_factory,
        session_status=SessionStatus.RUNNING,
        message_statuses=(MessageStatus.RUNNING,),
    )
    state = _build_state(
        next_command_type="complete_provider_response",
        pending_provider_request=PiPreparedProviderRequest(
            model_json={
                "id": "gpt-4.1-mini",
                "api": "openai-responses",
                "provider": "openai",
                "baseUrl": "https://api.openai.com/v1",
            },
            context_json={"systemPrompt": "You are helpful.", "messages": []},
            options_json={"reasoning": "low"},
        ),
    )

    updated = await activities.run_pi_llm_call(state)

    assert fake_executor.calls == [state]
    assert updated.pi_turn_state.pi_next_command_json == {
        "type": "complete_provider_response"
    }
    assert updated.pi_turn_state.pending_provider_request is None
    assert [event.event_json["type"] for event in updated.pi_turn_state.pending_provider_response_events] == [
        "start",
        "text_start",
        "text_delta",
        "text_end",
        "done",
    ]


@pytest.mark.asyncio
async def test_run_pi_tool_call_delegates_to_runner(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    fake_runner = FakePiSessionRunner()
    object_store = InMemoryObjectStore()
    activities = _build_activities(
        session_factory,
        pi_session_runner=fake_runner,
        object_store=object_store,
    )
    await _seed_session_context(
        session_factory,
        session_status=SessionStatus.RUNNING,
        message_statuses=(MessageStatus.RUNNING,),
    )
    state = _build_state(
        next_command_type="complete_tool_call",
        pending_tool_execution_requests=(
            PiToolExecutionRequest(
                tool_call_id="tool_1",
                tool_name="read",
                raw_arguments={"filePath": "README.md"},
                args={"filePath": "README.md"},
            ),
        ),
    )

    updated = await activities.run_pi_tool_call(state)

    assert fake_runner.tool_calls == [(state, None)]
    assert updated.pi_turn_state.pi_next_command_json == {
        "type": "complete_tool_call",
        "toolCallId": "tool_1",
        "result": {"content": [{"type": "text", "text": "echo"}]},
        "isError": False,
    }

    assert object_store._objects[
        (
            "runtime-state-test",
            build_session_runtime_object_key("sess_123", "pi"),
        )
    ] == (_SESSION_FILE_TEXT + '\n{"type":"message","id":"entry_tool"}').encode("utf-8")


@pytest.mark.asyncio
async def test_close_pi_session_execution_delegates_to_runner(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    fake_runner = FakePiSessionRunner()
    activities = _build_activities(session_factory, pi_session_runner=fake_runner)
    sandbox_session = PiSandboxSession(
        session_sandbox_id="ssbx_123",
    )

    await activities.close_pi_session_execution(sandbox_session)

    assert fake_runner.close_calls == [sandbox_session]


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
            status="completed",
            output={"parts": [{"type": "text", "text": "reply"}]},
            events=(
                SessionTurnEvent(
                    event_type="message.output.delta",
                    data={"type": "text_delta", "text": "reply"},
                ),
            ),
        ),
    )

    assert completed.status is MessageStatus.COMPLETED
    assert completed.output == {"parts": [{"type": "text", "text": "reply"}]}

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
    assert message.status == MessageStatus.COMPLETED.value
    assert message.output == {"parts": [{"type": "text", "text": "reply"}]}
    assert session_record is not None
    assert session_record.status == SessionStatus.IDLE.value
    assert session_record.last_message_status == MessageStatus.COMPLETED.value
    assert event_types == [
        "message.output.delta",
        "message.completed",
        "session.status_idle",
    ]
