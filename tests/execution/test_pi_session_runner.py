from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path
from pathlib import PurePosixPath

import pytest
from temporalio.converter import value_to_type

from agent_host.contracts import (
    PiHostRuntimeState,
    PiSandboxSession,
    PiSessionExecutionState,
    PiTurnResumeState,
    PiToolExecutionRequest,
    PreparedSessionExecution,
    SessionTurnEvent,
    SessionTurnResult,
)
from agent_host.execution import (
    PiSessionRunner,
    SandboxCommandResult,
    SessionSandboxAcquireResult,
)

_SESSION_FILE_TEXT = """{"type":"session","id":"pi_sess_123","timestamp":"2026-01-01T00:00:00.000Z","cwd":"/workspace"}"""


class FakeRuntimeEnvironmentResolver:
    async def build_for_session(self, session_id: str) -> dict[str, str]:
        return {"ANTHROPIC_API_KEY": f"key-for-{session_id}"}


class FakeSandbox:
    def __init__(
        self,
        *,
        sandbox_id: str = "sandbox_123",
        backend_name: str = "local",
        workspace_root: str = "/workspace",
        command_result: SandboxCommandResult | None = None,
    ) -> None:
        self.sandbox_id = sandbox_id
        self.backend_name = backend_name
        self.workspace_root = workspace_root
        self.command_result = command_result
        self.command_calls: list[
            tuple[tuple[str, ...], dict[str, str], float, str | None]
        ] = []
        self.written_files: dict[str, bytes] = {}
        self.created_directories: list[str] = []
        self.closed = False

    async def run_command(
        self,
        *,
        command: tuple[str, ...],
        envs: dict[str, str],
        timeout_seconds: float,
        stdin_text: str | None = None,
    ) -> SandboxCommandResult:
        self.command_calls.append((command, dict(envs), timeout_seconds, stdin_text))
        return self.command_result or SandboxCommandResult(
            exit_code=0,
            stdout="",
            stderr="",
        )

    async def path_exists(self, path: str) -> bool:
        return path in self.written_files

    async def make_dir(self, path: str) -> bool:
        self.created_directories.append(path)
        return True

    async def read_file(self, path: str) -> bytes:
        return self.written_files[path]

    async def write_file(self, path: str, data: bytes | str) -> None:
        if isinstance(data, str):
            self.written_files[path] = data.encode("utf-8")
            return
        self.written_files[path] = data

    async def close(self) -> None:
        self.closed = True


@dataclass(slots=True)
class CreateSandboxCall:
    session_id: str
    message_id: str
    attempt: int
    envs: dict[str, str]
    metadata: dict[str, str]
    timeout_seconds: int


class FakeSessionSandboxManager:
    def __init__(self, sandbox: FakeSandbox | None = None) -> None:
        self.sandbox = sandbox or FakeSandbox()
        self.create_calls: list[CreateSandboxCall] = []
        self.connect_calls: list[str] = []
        self.provider_calls: list[str] = []
        self.suspended_ids: list[str] = []
        self.terminated_ids: list[str] = []
        self.legacy_provider_handles: list[dict[str, str]] = []
        self.legacy_suspended: list[tuple[str, dict[str, str]]] = []
        self.legacy_terminated: list[tuple[str, dict[str, str]]] = []
        self.session_sandbox_id = "ssbx_123"

    async def acquire_for_prepared_execution(
        self,
        prepared: PreparedSessionExecution,
        *,
        runtime_environment: dict[str, str],
        session_sandbox_id: str | None = None,
        legacy_provider_handle_json: dict[str, str] | None = None,
    ) -> SessionSandboxAcquireResult:
        if prepared.execution_backend_id is not None:
            self.provider_calls.append(prepared.execution_backend_id)
        if legacy_provider_handle_json is not None:
            self.legacy_provider_handles.append(dict(legacy_provider_handle_json))
        if (
            session_sandbox_id is None
            and prepared.session_sandbox_id is None
            and legacy_provider_handle_json is None
        ):
            self.create_calls.append(
                CreateSandboxCall(
                    session_id=prepared.session_id,
                    message_id=prepared.message_id,
                    attempt=prepared.attempt,
                    envs=dict(runtime_environment),
                    metadata={"version_id": prepared.version_id},
                    timeout_seconds=45,
                )
            )
            return SessionSandboxAcquireResult(
                session_sandbox_id=self.session_sandbox_id,
                sandbox=self.sandbox,
                provisioned=True,
            )

        resolved_session_sandbox_id = (
            session_sandbox_id or prepared.session_sandbox_id or self.session_sandbox_id
        )
        self.connect_calls.append(resolved_session_sandbox_id)
        return SessionSandboxAcquireResult(
            session_sandbox_id=resolved_session_sandbox_id,
            sandbox=self.sandbox,
            provisioned=False,
        )

    async def acquire_existing_session_sandbox(
        self,
        *,
        session_sandbox_id: str | None,
        session_id: str,
        message_id: str,
        attempt: int,
        runtime_environment: dict[str, str],
        execution_backend_id: str | None = None,
        legacy_provider_handle_json: dict[str, str] | None = None,
    ) -> SessionSandboxAcquireResult:
        del session_id, message_id, attempt, runtime_environment, execution_backend_id
        if legacy_provider_handle_json is not None:
            self.legacy_provider_handles.append(dict(legacy_provider_handle_json))
        resolved_session_sandbox_id = session_sandbox_id or self.session_sandbox_id
        self.connect_calls.append(resolved_session_sandbox_id)
        return SessionSandboxAcquireResult(
            session_sandbox_id=resolved_session_sandbox_id,
            sandbox=self.sandbox,
            provisioned=False,
        )

    async def suspend_session_sandbox(self, session_sandbox_id: str) -> None:
        self.suspended_ids.append(session_sandbox_id)

    async def terminate_session_sandbox(self, session_sandbox_id: str) -> None:
        self.terminated_ids.append(session_sandbox_id)

    async def suspend_legacy_provider_sandbox(
        self,
        *,
        execution_backend_id: str,
        provider_handle_json: dict[str, str],
    ) -> None:
        self.legacy_suspended.append((execution_backend_id, dict(provider_handle_json)))

    async def terminate_legacy_provider_sandbox(
        self,
        *,
        execution_backend_id: str,
        provider_handle_json: dict[str, str],
    ) -> None:
        self.legacy_terminated.append(
            (execution_backend_id, dict(provider_handle_json))
        )


class FakePiSessionRunner(PiSessionRunner):
    def __init__(self, *, responses: list[dict[str, object]], **kwargs) -> None:
        super().__init__(**kwargs)
        self.responses = responses
        self.calls: list[tuple[dict[str, object], dict[str, str], str]] = []

    async def _invoke_runner(  # type: ignore[override]
        self,
        sandbox: FakeSandbox,
        payload: dict[str, object],
        *,
        runtime_environment: dict[str, str],
    ) -> dict[str, object]:
        self.calls.append((payload, runtime_environment, sandbox.sandbox_id))
        if not self.responses:
            raise AssertionError("No fake Pi runner response was configured.")
        return self.responses.pop(0)

    def _build_runtime_archive_bytes(self) -> bytes:  # type: ignore[override]
        return b"runtime-archive"


def _build_prepared() -> PreparedSessionExecution:
    return PreparedSessionExecution(
        session_id="sess_123",
        message_id="msg_123",
        attempt=1,
        version_id="ver_123",
        manifest_json={"sdk": "pi", "entrypoint": "src/agent.ts:agent"},
        message_parts=[{"type": "text", "text": "Hello from Dari"}],
        message_metadata={"ticket_id": "T-1042"},
        version_runtime_metadata_json=None,
        execution_backend_id="execb_123",
    )


def _build_state(pi_next_command_json: dict[str, object]) -> PiSessionExecutionState:
    return PiSessionExecutionState(
        session_id="sess_123",
        message_id="msg_123",
        attempt=1,
        host_runtime_state=PiHostRuntimeState(
            session_sandbox_id="ssbx_123",
        ),
        pi_turn_state=PiTurnResumeState(
            pi_loop_state_json={
                "phase": "awaiting_assistant",
                "terminalStatus": "running",
            },
            pi_next_command_json=pi_next_command_json,
        ),
    )


def _sandbox_path(*parts: str) -> str:
    return str(PurePosixPath("/workspace").joinpath(*parts))


@pytest.mark.asyncio
async def test_pi_session_runner_stages_runtime_in_fresh_sandbox() -> None:
    sandbox_provider = FakeSessionSandboxManager()
    runner = FakePiSessionRunner(
        responses=[
            {
                "ok": True,
                "state": {
                    "phase": "preparing_prompt",
                    "terminalStatus": "running",
                },
                "sessionFileText": _SESSION_FILE_TEXT,
            }
        ],
        runtime_root=Path("/tmp/runtime"),
        node_executable="node",
        session_sandbox_manager=sandbox_provider,
        runtime_environment_resolver=FakeRuntimeEnvironmentResolver(),
        sandbox_timeout_seconds=45,
        runner_timeout_seconds=30,
    )

    boundary = await runner.initialize_execution(_build_prepared())
    state = boundary.state

    assert sandbox_provider.create_calls == [
        CreateSandboxCall(
            session_id="sess_123",
            message_id="msg_123",
            attempt=1,
            envs={"ANTHROPIC_API_KEY": "key-for-sess_123"},
            metadata={"version_id": "ver_123"},
            timeout_seconds=45,
        )
    ]
    assert sandbox_provider.provider_calls == ["execb_123"]
    assert sandbox_provider.sandbox.written_files == {
        _sandbox_path(".dari", "agent-resources", "runtime-config.json"): (
            b'{"executionBackend":"sandbox","toolProfile":{"builtinTools":["read","bash","edit","write"]}}'
        ),
        _sandbox_path(".dari", "pi-runtime.tar.gz"): b"runtime-archive",
    }
    assert len(sandbox_provider.sandbox.command_calls) == 1
    assert sandbox_provider.sandbox.command_calls[0][0][:2] == ("sh", "-c")
    assert "npm ci" not in sandbox_provider.sandbox.command_calls[0][0][2]
    assert state.host_runtime_state.session_sandbox_id == "ssbx_123"
    assert state.pi_turn_state.pi_next_command_json == {"type": "prepare_prompt"}
    assert state.pi_turn_state.pi_loop_state_json == {
        "phase": "preparing_prompt",
        "terminalStatus": "running",
    }
    assert boundary.session_file_text == _SESSION_FILE_TEXT
    assert runner.calls == [
        (
            {
                "command": "initialize_session_loop",
                "cwd": "/workspace",
                "agentDir": "/workspace/.dari/pi-agent-host",
                "prompt": "Hello from Dari",
            },
            {"ANTHROPIC_API_KEY": "key-for-sess_123"},
            "sandbox_123",
        )
    ]


def test_temporal_converter_accepts_legacy_pi_sandbox_contracts() -> None:
    sandbox_session = value_to_type(
        PiSandboxSession,
        {
            "sandbox_id": "sandbox_legacy",
            "backend_name": "e2b",
            "execution_backend_id": "execb_123",
        },
        [],
    )
    host_runtime_state = value_to_type(
        PiHostRuntimeState,
        {
            "sandbox_id": "sandbox_legacy",
            "backend_name": "e2b",
            "execution_backend_id": "execb_123",
            "version_runtime_metadata_json": {
                "agent_host": {"execution_backend": "sandbox"}
            },
        },
        [],
    )

    assert sandbox_session == PiSandboxSession(
        session_sandbox_id=None,
        sandbox_id="sandbox_legacy",
        backend_name="e2b",
        execution_backend_id="execb_123",
    )
    assert host_runtime_state == PiHostRuntimeState(
        session_sandbox_id=None,
        sandbox_id="sandbox_legacy",
        backend_name="e2b",
        execution_backend_id="execb_123",
        version_runtime_metadata_json={"agent_host": {"execution_backend": "sandbox"}},
    )


@pytest.mark.asyncio
async def test_pi_session_runner_can_resume_legacy_sandbox_handle() -> None:
    sandbox_provider = FakeSessionSandboxManager()
    runner = FakePiSessionRunner(
        responses=[
            {
                "ok": True,
                "state": {
                    "phase": "preparing_prompt",
                    "terminalStatus": "running",
                },
                "sessionFileText": _SESSION_FILE_TEXT,
            }
        ],
        runtime_root=Path("/tmp/runtime"),
        node_executable="node",
        session_sandbox_manager=sandbox_provider,
        runtime_environment_resolver=FakeRuntimeEnvironmentResolver(),
        sandbox_timeout_seconds=45,
        runner_timeout_seconds=30,
    )

    boundary = await runner.initialize_execution(
        _build_prepared(),
        sandbox_session=PiSandboxSession(
            session_sandbox_id=None,
            sandbox_id="sandbox_legacy",
            backend_name="e2b",
            execution_backend_id="execb_123",
        ),
    )

    assert sandbox_provider.create_calls == []
    assert sandbox_provider.connect_calls == ["ssbx_123"]
    assert sandbox_provider.legacy_provider_handles == [
        {"sandbox_id": "sandbox_legacy", "backend_name": "e2b"}
    ]
    assert boundary.state.host_runtime_state.session_sandbox_id == "ssbx_123"


@pytest.mark.asyncio
async def test_pi_session_runner_can_resume_legacy_host_runtime_state() -> None:
    sandbox_provider = FakeSessionSandboxManager()
    runner = FakePiSessionRunner(
        responses=[
            {
                "ok": True,
                "result": {
                    "state": {
                        "phase": "completed",
                        "terminalStatus": "completed",
                    },
                    "nextAction": "completed",
                    "terminalMessages": [
                        {
                            "role": "assistant",
                            "content": [{"type": "text", "text": "done"}],
                        }
                    ],
                },
                "sessionFileText": _SESSION_FILE_TEXT,
            }
        ],
        runtime_root=Path("/tmp/runtime"),
        node_executable="node",
        session_sandbox_manager=sandbox_provider,
        runtime_environment_resolver=FakeRuntimeEnvironmentResolver(),
        sandbox_timeout_seconds=45,
        runner_timeout_seconds=30,
    )
    legacy_state = replace(
        _build_state({"type": "prepare_prompt"}),
        host_runtime_state=PiHostRuntimeState(
            session_sandbox_id=None,
            sandbox_id="sandbox_legacy",
            backend_name="e2b",
            execution_backend_id="execb_123",
            version_runtime_metadata_json={
                "agent_host": {"execution_backend": "sandbox"}
            },
        ),
    )

    completed = await runner.run_step(legacy_state)

    assert sandbox_provider.connect_calls == ["ssbx_123"]
    assert sandbox_provider.legacy_provider_handles == [
        {"sandbox_id": "sandbox_legacy", "backend_name": "e2b"}
    ]
    assert completed.state.host_runtime_state.session_sandbox_id == "ssbx_123"


@pytest.mark.asyncio
async def test_pi_session_runner_caches_step_and_tool_results_by_input() -> None:
    sandbox_provider = FakeSessionSandboxManager()
    runner = FakePiSessionRunner(
        responses=[
            {
                "ok": True,
                "result": {
                    "state": {
                        "phase": "awaiting_tool_execution",
                        "terminalStatus": "running",
                    },
                    "nextAction": "complete_tool_call",
                    "toolExecutionRequests": [
                        {
                            "toolCallId": "tool_1",
                            "toolName": "read",
                            "rawArguments": {"filePath": "README.md"},
                            "args": {"filePath": "README.md"},
                        }
                    ],
                    "coreEvents": [
                        {"type": "turn_start"},
                        {
                            "type": "message_update",
                            "assistantMessageEvent": {
                                "type": "text_delta",
                                "delta": "Reading",
                            },
                        },
                    ],
                    "sessionEvents": [
                        {
                            "type": "queue_update",
                            "steering": [],
                            "followUp": [],
                        },
                        {
                            "type": "compaction_start",
                            "reason": "threshold",
                        },
                    ],
                    "sessionOps": [
                        {
                            "type": "append_custom_message",
                            "customType": "agent_host.note",
                            "content": "prepared",
                            "display": True,
                        }
                    ],
                },
                "sessionFileText": _SESSION_FILE_TEXT,
            },
            {
                "ok": True,
                "result": {
                    "content": [{"type": "text", "text": "README contents"}],
                    "details": None,
                },
                "isError": False,
                "sessionFileText": _SESSION_FILE_TEXT
                + '\n{"type":"message","id":"entry_1"}',
            },
            {
                "ok": True,
                "result": {
                    "state": {
                        "phase": "completed",
                        "terminalStatus": "completed",
                    },
                    "nextAction": "completed",
                    "terminalMessages": [
                        {
                            "role": "assistant",
                            "content": [{"type": "text", "text": "All done"}],
                        }
                    ],
                },
                "sessionFileText": _SESSION_FILE_TEXT
                + '\n{"type":"message","id":"entry_2"}',
            },
        ],
        runtime_root=Path("/tmp/runtime"),
        node_executable="node",
        session_sandbox_manager=sandbox_provider,
        runtime_environment_resolver=FakeRuntimeEnvironmentResolver(),
        sandbox_timeout_seconds=45,
        runner_timeout_seconds=30,
    )

    initial_state = _build_state({"type": "prepare_tool_calls"})

    first_step = await runner.run_step(initial_state)
    cached_step = await runner.run_step(initial_state)

    assert first_step == cached_step
    assert (
        first_step.state.pi_turn_state.pending_tool_execution_requests[0].tool_name
        == "read"
    )
    assert first_step.state.pi_turn_state.pi_next_command_json == {
        "type": "complete_tool_call"
    }
    assert first_step.session_file_text == _SESSION_FILE_TEXT
    assert first_step.events == (
        SessionTurnEvent(
            event_type="tool.call.prepared",
            data={
                "tool_call_id": "tool_1",
                "tool_name": "read",
                "raw_arguments": {"filePath": "README.md"},
                "args": {"filePath": "README.md"},
            },
        ),
        SessionTurnEvent(event_type="assistant.turn.start", data={}),
        SessionTurnEvent(
            event_type="message.output.delta",
            data={"type": "text_delta", "text": "Reading"},
        ),
        SessionTurnEvent(
            event_type="session.queue.updated",
            data={"steering": [], "followUp": []},
        ),
        SessionTurnEvent(
            event_type="session.compaction.start",
            data={"reason": "threshold"},
        ),
        SessionTurnEvent(
            event_type="session.custom_message.persisted",
            data={
                "custom_type": "agent_host.note",
                "content": "prepared",
                "display": True,
                "details": None,
            },
        ),
    )

    first_tool = await runner.execute_tool_call(first_step.state)
    cached_tool = await runner.execute_tool_call(first_step.state)

    assert first_tool == cached_tool
    assert first_tool.state.pi_turn_state.pi_next_command_json == {
        "type": "complete_tool_call",
        "toolCallId": "tool_1",
        "result": {
            "content": [{"type": "text", "text": "README contents"}],
            "details": None,
        },
        "isError": False,
    }
    assert (
        first_tool.session_file_text
        == _SESSION_FILE_TEXT + '\n{"type":"message","id":"entry_1"}'
    )

    completed = await runner.run_step(first_tool.state)

    assert completed.state.terminal_turn_result == SessionTurnResult(
        status="completed",
        output={"parts": [{"type": "text", "text": "All done"}]},
        events=(
            SessionTurnEvent(
                event_type="message.output.delta",
                data={"type": "text_delta", "text": "All done"},
            ),
        ),
    )
    assert len(runner.calls) == 3
    assert [payload["command"] for payload, _env, _sandbox_id in runner.calls] == [
        "step_session_loop",
        "execute_tool_call",
        "step_session_loop",
    ]


@pytest.mark.asyncio
async def test_pi_session_runner_does_not_reuse_tool_cache_across_messages() -> None:
    sandbox_provider = FakeSessionSandboxManager()
    runner = FakePiSessionRunner(
        responses=[
            {
                "ok": True,
                "result": {
                    "content": [{"type": "text", "text": "README contents"}],
                    "details": None,
                },
                "isError": False,
                "sessionFileText": _SESSION_FILE_TEXT
                + '\n{"type":"message","id":"entry_1"}',
            },
            {
                "ok": True,
                "result": {
                    "content": [{"type": "text", "text": "Different contents"}],
                    "details": None,
                },
                "isError": False,
                "sessionFileText": _SESSION_FILE_TEXT
                + '\n{"type":"message","id":"entry_2"}',
            },
        ],
        runtime_root=Path("/tmp/runtime"),
        node_executable="node",
        session_sandbox_manager=sandbox_provider,
        runtime_environment_resolver=FakeRuntimeEnvironmentResolver(),
        sandbox_timeout_seconds=45,
        runner_timeout_seconds=30,
    )

    first_state = PiSessionExecutionState(
        session_id="sess_123",
        message_id="msg_123",
        attempt=1,
        host_runtime_state=PiHostRuntimeState(
            session_sandbox_id="ssbx_123",
        ),
        pi_turn_state=PiTurnResumeState(
            pi_loop_state_json={
                "phase": "awaiting_tool_execution",
                "terminalStatus": "running",
            },
            pi_next_command_json={"type": "prepare_tool_calls"},
            pending_tool_execution_requests=(
                PiToolExecutionRequest(
                    tool_call_id="tool_1",
                    tool_name="read",
                    raw_arguments={"filePath": "README.md"},
                    args={"filePath": "README.md"},
                ),
            ),
        ),
    )
    second_state = PiSessionExecutionState(
        session_id="sess_123",
        message_id="msg_456",
        attempt=1,
        host_runtime_state=PiHostRuntimeState(
            session_sandbox_id="ssbx_123",
        ),
        pi_turn_state=PiTurnResumeState(
            pi_loop_state_json={
                "phase": "awaiting_tool_execution",
                "terminalStatus": "running",
            },
            pi_next_command_json={"type": "prepare_tool_calls"},
            pending_tool_execution_requests=(
                PiToolExecutionRequest(
                    tool_call_id="tool_1",
                    tool_name="read",
                    raw_arguments={"filePath": "README.md"},
                    args={"filePath": "README.md"},
                ),
            ),
        ),
    )

    first_tool = await runner.execute_tool_call(first_state)
    second_tool = await runner.execute_tool_call(second_state)

    assert first_tool.state.pi_turn_state.pi_next_command_json["result"] == {
        "content": [{"type": "text", "text": "README contents"}],
        "details": None,
    }
    assert second_tool.state.pi_turn_state.pi_next_command_json["result"] == {
        "content": [{"type": "text", "text": "Different contents"}],
        "details": None,
    }
    assert [payload["command"] for payload, _env, _sandbox_id in runner.calls] == [
        "execute_tool_call",
        "execute_tool_call",
    ]


@pytest.mark.asyncio
async def test_pi_session_runner_emits_terminal_delta_for_each_text_block() -> None:
    terminal_turn_result = SessionTurnResult(
        status="completed",
        output={
            "parts": [
                {"type": "text", "text": "First block"},
                {"type": "text", "text": "Second block"},
            ]
        },
        events=(
            SessionTurnEvent(
                event_type="message.output.delta",
                data={"type": "text_delta", "text": "First block"},
            ),
            SessionTurnEvent(
                event_type="message.output.delta",
                data={"type": "text_delta", "text": "Second block"},
            ),
        ),
    )

    completed = await FakePiSessionRunner(
        responses=[
            {
                "ok": True,
                "result": {
                    "state": {
                        "phase": "completed",
                        "terminalStatus": "completed",
                    },
                    "nextAction": "completed",
                    "terminalMessages": [
                        {
                            "role": "assistant",
                            "content": [
                                {"type": "text", "text": "First block"},
                                {"type": "text", "text": "Second block"},
                            ],
                        }
                    ],
                },
                "sessionFileText": _SESSION_FILE_TEXT,
            },
        ],
        runtime_root=Path("/tmp/runtime"),
        node_executable="node",
        session_sandbox_manager=FakeSessionSandboxManager(),
        runtime_environment_resolver=FakeRuntimeEnvironmentResolver(),
        sandbox_timeout_seconds=45,
        runner_timeout_seconds=30,
    ).run_step(_build_state({"type": "prepare_prompt"}))

    assert completed.state.terminal_turn_result == terminal_turn_result


@pytest.mark.asyncio
async def test_pi_session_runner_can_close_existing_sandbox() -> None:
    sandbox = FakeSandbox()
    sandbox_provider = FakeSessionSandboxManager(sandbox=sandbox)
    runner = FakePiSessionRunner(
        responses=[],
        runtime_root=Path("/tmp/runtime"),
        node_executable="node",
        session_sandbox_manager=sandbox_provider,
        runtime_environment_resolver=FakeRuntimeEnvironmentResolver(),
        sandbox_timeout_seconds=45,
        runner_timeout_seconds=30,
    )

    await runner.close_execution(
        PiSandboxSession(
            session_sandbox_id="ssbx_123",
        )
    )

    assert sandbox_provider.suspended_ids == ["ssbx_123"]


@pytest.mark.asyncio
async def test_pi_session_runner_can_close_legacy_sandbox_handle() -> None:
    sandbox_provider = FakeSessionSandboxManager()
    runner = FakePiSessionRunner(
        responses=[],
        runtime_root=Path("/tmp/runtime"),
        node_executable="node",
        session_sandbox_manager=sandbox_provider,
        runtime_environment_resolver=FakeRuntimeEnvironmentResolver(),
        sandbox_timeout_seconds=45,
        runner_timeout_seconds=30,
    )

    await runner.close_execution(
        PiSandboxSession(
            session_sandbox_id=None,
            sandbox_id="sandbox_legacy",
            backend_name="e2b",
            execution_backend_id="execb_123",
        )
    )

    assert sandbox_provider.legacy_suspended == [
        ("execb_123", {"sandbox_id": "sandbox_legacy", "backend_name": "e2b"})
    ]


@pytest.mark.asyncio
async def test_pi_session_runner_invokes_node_with_stdin_request_payload() -> None:
    sandbox = FakeSandbox(
        command_result=SandboxCommandResult(
            exit_code=0,
            stdout='{"ok":true,"state":{"phase":"preparing_prompt"}}',
            stderr="",
        )
    )
    runner = PiSessionRunner(
        runtime_root=Path("/tmp/runtime"),
        node_executable="node",
        session_sandbox_manager=FakeSessionSandboxManager(sandbox=sandbox),
        runtime_environment_resolver=FakeRuntimeEnvironmentResolver(),
        sandbox_timeout_seconds=45,
        runner_timeout_seconds=30,
    )

    payload = await runner._invoke_runner(  # type: ignore[attr-defined]
        sandbox,
        {
            "command": "initialize_session_loop",
            "cwd": "/workspace",
            "agentDir": "/workspace/.dari/pi-agent-host",
            "prompt": "Hello from Dari",
        },
        runtime_environment={"ANTHROPIC_API_KEY": "key-for-sess_123"},
    )

    assert payload == {"ok": True, "state": {"phase": "preparing_prompt"}}
    assert sandbox.command_calls[0][0] == (
        "node",
        "--import",
        "/workspace/.dari/pi-runtime/node_modules/tsx/dist/loader.mjs",
        "/workspace/.dari/pi-runtime/runner.mjs",
    )
    assert sandbox.command_calls[0][3] == (
        '{"agentDir":"/workspace/.dari/pi-agent-host","command":"initialize_session_loop","cwd":"/workspace","prompt":"Hello from Dari"}\n'
    )


@pytest.mark.asyncio
async def test_pi_session_runner_materializes_managed_resources() -> None:
    sandbox_provider = FakeSessionSandboxManager()
    runner = FakePiSessionRunner(
        responses=[
            {
                "ok": True,
                "state": {
                    "phase": "preparing_prompt",
                    "terminalStatus": "running",
                },
            }
        ],
        runtime_root=Path("/tmp/runtime"),
        node_executable="node",
        session_sandbox_manager=sandbox_provider,
        runtime_environment_resolver=FakeRuntimeEnvironmentResolver(),
        sandbox_timeout_seconds=45,
        runner_timeout_seconds=30,
    )

    prepared = _build_prepared()
    prepared = PreparedSessionExecution(
        session_id=prepared.session_id,
        message_id=prepared.message_id,
        attempt=prepared.attempt,
        version_id=prepared.version_id,
        manifest_json=prepared.manifest_json,
        message_parts=prepared.message_parts,
        message_metadata=prepared.message_metadata,
        version_runtime_metadata_json={
            "agent_host": {
                "execution_backend": "sandbox",
                "managed_resources": {
                    "files": [
                        {
                            "path": "AGENTS.md",
                            "content": "# Runtime instructions\n",
                        },
                        {
                            "path": "skills/review/SKILL.md",
                            "content": "---\nname: review\ndescription: Review code changes.\n---\nRead the diff carefully.\n",
                        },
                    ],
                    "tool_profile": {
                        "builtin_tools": ["read", "bash"],
                    },
                },
            }
        },
        execution_backend_id=prepared.execution_backend_id,
    )

    await runner.initialize_execution(prepared)

    assert (
        sandbox_provider.sandbox.written_files[
            _sandbox_path(".dari", "agent-resources", "runtime-config.json")
        ]
        == b'{"executionBackend":"sandbox","toolProfile":{"builtinTools":["read","bash"]}}'
    )
    assert (
        sandbox_provider.sandbox.written_files[
            _sandbox_path(".dari", "agent-resources", "AGENTS.md")
        ]
        == b"# Runtime instructions\n"
    )
    assert sandbox_provider.sandbox.written_files[
        _sandbox_path(".dari", "agent-resources", "skills", "review", "SKILL.md")
    ] == (
        b"---\nname: review\ndescription: Review code changes.\n---\nRead the diff carefully.\n"
    )


@pytest.mark.asyncio
async def test_pi_session_runner_rejects_worker_only_execution_backend() -> None:
    runner = FakePiSessionRunner(
        responses=[],
        runtime_root=Path("/tmp/runtime"),
        node_executable="node",
        session_sandbox_manager=FakeSessionSandboxManager(),
        runtime_environment_resolver=FakeRuntimeEnvironmentResolver(),
        sandbox_timeout_seconds=45,
        runner_timeout_seconds=30,
    )
    prepared = _build_prepared()
    prepared = PreparedSessionExecution(
        session_id=prepared.session_id,
        message_id=prepared.message_id,
        attempt=prepared.attempt,
        version_id=prepared.version_id,
        manifest_json=prepared.manifest_json,
        message_parts=prepared.message_parts,
        message_metadata=prepared.message_metadata,
        version_runtime_metadata_json={
            "agent_host": {
                "execution_backend": "worker",
            }
        },
        execution_backend_id=prepared.execution_backend_id,
    )

    with pytest.raises(RuntimeError, match="execution_backend"):
        await runner.initialize_execution(prepared)
