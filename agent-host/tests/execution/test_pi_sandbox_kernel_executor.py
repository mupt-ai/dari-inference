from __future__ import annotations

from dataclasses import dataclass
import json
from typing import Any

import pytest

from agent_host.contracts import (
    PiWorkflowKernelInitializeRequest,
    PiWorkflowKernelState,
    PiWorkflowKernelStepRequest,
    PreparedSessionExecution,
)
from agent_host.execution.pi.sandbox_kernel_executor import PiSandboxKernelExecutor
from agent_host.execution.pi.snapshot_store import (
    ObjectStorePiWorkflowSnapshotStore,
    PiWorkflowSnapshotBundle,
)
from agent_host.execution.sandboxes.runtime import SandboxCommandResult
from agent_host.execution.storage.object_store import InMemoryObjectStore


@dataclass(frozen=True, slots=True)
class _Acquisition:
    sandbox: "_FakeSandbox"
    session_sandbox_id: str = "sandbox_123"
    provisioned: bool = False


class _FakeSandbox:
    sandbox_id = "sandbox_123"
    backend_name = "fake"
    bundle_root = "/bundle"
    workspace_root = "/workspace"

    def __init__(self) -> None:
        self.files: dict[str, bytes | str] = {}
        self.commands: list[dict[str, Any]] = []
        self.responses: list[dict[str, Any]] = []

    async def write_file(self, path: str, data: bytes | str) -> None:
        self.files[path] = data

    async def run_command(
        self,
        *,
        command: tuple[str, ...],
        envs: dict[str, str],
        timeout_seconds: float,
        stdin_text: str | None = None,
    ) -> SandboxCommandResult:
        self.commands.append(
            {
                "command": command,
                "envs": envs,
                "timeout_seconds": timeout_seconds,
                "stdin": json.loads(stdin_text or "{}"),
            }
        )
        response = self.responses.pop(0)
        return SandboxCommandResult(
            exit_code=0,
            stdout=json.dumps(response),
            stderr="",
        )


class _FakeSandboxManager:
    def __init__(self, sandbox: _FakeSandbox) -> None:
        self.sandbox = sandbox
        self.prepared_calls: list[PreparedSessionExecution] = []

    async def acquire_for_prepared_execution(
        self,
        prepared: PreparedSessionExecution,
        *,
        runtime_environment: dict[str, str],
    ) -> _Acquisition:
        self.prepared_calls.append(prepared)
        return _Acquisition(sandbox=self.sandbox)


class _FakeRuntimeEnvironmentResolver:
    async def build_sandbox_environment(self, session_id: str) -> dict[str, str]:
        return {"SESSION_ID": session_id}


def _prepared() -> PreparedSessionExecution:
    return PreparedSessionExecution(
        session_id="sess_123",
        message_id="msg_123",
        attempt=1,
        version_id="ver_123",
        message_parts=[{"type": "text", "text": "hello"}],
        version_runtime_metadata_json=None,
    )


def _executor(sandbox: _FakeSandbox) -> PiSandboxKernelExecutor:
    return PiSandboxKernelExecutor(
        session_sandbox_manager=_FakeSandboxManager(sandbox),  # type: ignore[arg-type]
        runtime_environment_resolver=_FakeRuntimeEnvironmentResolver(),  # type: ignore[arg-type]
        snapshot_store=ObjectStorePiWorkflowSnapshotStore(
            object_store=InMemoryObjectStore(),
            bucket="pi-snapshots",
        ),
        timeout_seconds=12,
        pi_sdk_import="/opt/pi/index.js",
    )


@pytest.mark.asyncio
async def test_initialize_runs_sandbox_runner_and_persists_snapshot() -> None:
    sandbox = _FakeSandbox()
    sandbox.responses.append(
        {
            "initialized": {"next_command_json": {"type": "prepare_prompt"}},
            "snapshot": {
                "environment": {"cwd": "/workspace"},
                "sessionLog": {"entries": []},
                "workflowState": {"phase": "preparing_prompt"},
                "schemaVersion": 1,
            },
        }
    )
    executor = _executor(sandbox)

    result = await executor.initialize(
        prepared=_prepared(),
        request=PiWorkflowKernelInitializeRequest(
            session_id="sess_123",
            message_id="msg_123",
            attempt=1,
            message_parts=[{"type": "text", "text": "hello"}],
            version_runtime_metadata_json=None,
        ),
    )

    assert result.next_command_json == {"type": "prepare_prompt"}
    assert result.state.snapshot_ref.object_key.startswith(
        "session-runtimes/pi/sess_123/snapshots/"
    )
    command = sandbox.commands[0]
    assert command["command"] == (
        "node",
        "/workspace/.dari/agent-resources/pi-kernel-runner.cjs",
    )
    assert command["envs"]["DARI_PI_SDK_IMPORT"] == "/opt/pi/index.js"
    assert command["envs"]["DARI_SANDBOX_WORKSPACE_ROOT"] == "/workspace"
    assert command["stdin"]["operation"] == "initialize"


@pytest.mark.asyncio
async def test_step_maps_external_requests_and_internal_events() -> None:
    sandbox = _FakeSandbox()
    snapshot_store = ObjectStorePiWorkflowSnapshotStore(
        object_store=InMemoryObjectStore(),
        bucket="pi-snapshots",
    )
    initial_ref = await snapshot_store.write_snapshot(
        session_id="sess_123",
        bundle=PiWorkflowSnapshotBundle(
            environment={"cwd": "/workspace"},
            session_log={"entries": []},
            workflow_state={"phase": "awaiting_tool_preflight"},
        ),
    )
    sandbox.responses.append(
        {
            "result": {
                "state": {"phase": "awaiting_tool_execution"},
                "nextAction": "complete_tool_call",
                "toolExecutionRequests": [
                    {
                        "toolCallId": "call_1",
                        "toolName": "read",
                        "rawArguments": {"path": "README.md"},
                        "args": {"path": "README.md"},
                    }
                ],
                "coreEvents": [{"type": "turn_start"}],
                "sessionEvents": [],
            },
            "snapshot": {
                "environment": {"cwd": "/workspace"},
                "sessionLog": {"entries": []},
                "workflowState": {"phase": "awaiting_tool_execution"},
                "schemaVersion": 1,
            },
        }
    )
    executor = PiSandboxKernelExecutor(
        session_sandbox_manager=_FakeSandboxManager(sandbox),  # type: ignore[arg-type]
        runtime_environment_resolver=_FakeRuntimeEnvironmentResolver(),  # type: ignore[arg-type]
        snapshot_store=snapshot_store,
    )

    result = await executor.step(
        prepared=_prepared(),
        request=PiWorkflowKernelStepRequest(
            state=PiWorkflowKernelState(
                session_id="sess_123",
                message_id="msg_123",
                attempt=1,
                snapshot_ref=initial_ref,
            ),
            command_json={"type": "prepare_tool_calls"},
        ),
    )

    assert result.next_action == "complete_tool_call"
    assert result.tool_execution_requests[0].tool_call_id == "call_1"
    assert [event.event_type for event in result.events] == [
        "tool.call.prepared",
        "assistant.turn.start",
    ]
    assert result.state.snapshot_ref != initial_ref
    assert sandbox.commands[0]["stdin"]["operation"] == "step"


@pytest.mark.asyncio
async def test_step_builds_terminal_turn_result() -> None:
    sandbox = _FakeSandbox()
    snapshot_store = ObjectStorePiWorkflowSnapshotStore(
        object_store=InMemoryObjectStore(),
        bucket="pi-snapshots",
    )
    initial_ref = await snapshot_store.write_snapshot(
        session_id="sess_123",
        bundle=PiWorkflowSnapshotBundle(
            environment={},
            session_log={},
            workflow_state={"phase": "awaiting_turn_close"},
        ),
    )
    sandbox.responses.append(
        {
            "result": {
                "state": {"terminalStatus": "completed"},
                "nextAction": "completed",
                "terminalMessages": [
                    {
                        "role": "assistant",
                        "content": [{"type": "text", "text": "done"}],
                    }
                ],
            },
            "snapshot": {
                "environment": {},
                "sessionLog": {},
                "workflowState": {"terminalStatus": "completed"},
                "schemaVersion": 1,
                "lastTerminalMessages": [
                    {
                        "role": "assistant",
                        "content": [{"type": "text", "text": "done"}],
                    }
                ],
            },
        }
    )
    executor = PiSandboxKernelExecutor(
        session_sandbox_manager=_FakeSandboxManager(sandbox),  # type: ignore[arg-type]
        runtime_environment_resolver=_FakeRuntimeEnvironmentResolver(),  # type: ignore[arg-type]
        snapshot_store=snapshot_store,
    )

    result = await executor.step(
        prepared=_prepared(),
        request=PiWorkflowKernelStepRequest(
            state=PiWorkflowKernelState(
                session_id="sess_123",
                message_id="msg_123",
                attempt=1,
                snapshot_ref=initial_ref,
            ),
            command_json={"type": "finalize_turn"},
        ),
    )

    assert result.terminal_turn_result is not None
    assert result.terminal_turn_result.status == "completed"
    assert result.terminal_turn_result.output == {
        "parts": [{"type": "text", "text": "done"}]
    }
