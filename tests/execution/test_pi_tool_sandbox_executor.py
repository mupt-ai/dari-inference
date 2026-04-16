from __future__ import annotations

from dataclasses import dataclass

import pytest

from agent_host.contracts import (
    PiToolExecutionContext,
    PiToolExecutionRequest,
    PreparedSessionExecution,
)
from agent_host.execution import (
    LocalRuntimeSandboxProvider,
    PiToolSandboxExecutor,
    SessionSandboxAcquireResult,
)


@dataclass(slots=True)
class FakeRuntimeEnvironmentResolver:
    calls: list[str]

    async def build_for_session(self, session_id: str) -> dict[str, str]:
        self.calls.append(session_id)
        return {"TEST_ENV": "1"}


class FakeSessionSandboxManager:
    def __init__(self, sandbox) -> None:
        self._sandbox = sandbox
        self.calls: list[tuple[PiToolExecutionContext, dict[str, str]]] = []

    async def acquire_for_tool_execution(
        self,
        tool_context: PiToolExecutionContext,
        *,
        runtime_environment: dict[str, str],
    ) -> SessionSandboxAcquireResult:
        self.calls.append((tool_context, runtime_environment))
        return SessionSandboxAcquireResult(
            session_sandbox_id="ssbx_123",
            sandbox=self._sandbox,
            provisioned=False,
        )


def _build_prepared() -> PreparedSessionExecution:
    return PreparedSessionExecution(
        session_id="sess_123",
        message_id="msg_123",
        attempt=1,
        version_id="ver_123",
        manifest_json={"harness": "pi", "sdk": "pi"},
        message_parts=[{"type": "text", "text": "hello"}],
        version_runtime_metadata_json={"agent_host": {"execution_backend": "sandbox"}},
        execution_backend_id="execb_123",
        session_sandbox_id="ssbx_123",
    )


@pytest.mark.asyncio
async def test_pi_tool_sandbox_executor_reads_and_writes_workspace_files() -> None:
    provider = LocalRuntimeSandboxProvider()
    sandbox = await provider.create_sandbox(
        session_id="sess_123",
        message_id="msg_123",
        attempt=1,
        envs={},
        metadata={},
        timeout_seconds=60,
    )
    prepared = _build_prepared()
    env_resolver = FakeRuntimeEnvironmentResolver(calls=[])
    sandbox_manager = FakeSessionSandboxManager(sandbox)
    executor = PiToolSandboxExecutor(
        session_sandbox_manager=sandbox_manager,
        runtime_environment_resolver=env_resolver,
    )

    try:
        write_result = await executor.execute_tool_call(
            prepared=prepared,
            request=PiToolExecutionRequest(
                tool_call_id="tool_write",
                tool_name="write",
                raw_arguments={"filePath": "notes.txt", "content": "hello"},
                args={"filePath": "notes.txt", "content": "hello"},
            ),
        )
        read_result = await executor.execute_tool_call(
            prepared=prepared,
            request=PiToolExecutionRequest(
                tool_call_id="tool_read",
                tool_name="read",
                raw_arguments={"filePath": "notes.txt"},
                args={"filePath": "notes.txt"},
            ),
        )
    finally:
        await sandbox.close()

    assert write_result.is_error is False
    assert write_result.result == {
        "content": [{"type": "text", "text": "Wrote notes.txt"}],
        "details": {"filePath": "notes.txt", "bytesWritten": 5},
    }
    assert read_result.is_error is False
    assert read_result.result == {
        "content": [{"type": "text", "text": "hello"}],
        "details": {"filePath": "notes.txt", "sizeBytes": 5},
    }
    assert env_resolver.calls == ["sess_123", "sess_123"]
    tool_context = prepared.as_tool_execution_context()
    assert sandbox_manager.calls == [
        (tool_context, {"TEST_ENV": "1"}),
        (tool_context, {"TEST_ENV": "1"}),
    ]


@pytest.mark.asyncio
async def test_pi_tool_sandbox_executor_edits_and_runs_bash() -> None:
    provider = LocalRuntimeSandboxProvider()
    sandbox = await provider.create_sandbox(
        session_id="sess_123",
        message_id="msg_123",
        attempt=1,
        envs={},
        metadata={},
        timeout_seconds=60,
    )
    prepared = _build_prepared()
    executor = PiToolSandboxExecutor(
        session_sandbox_manager=FakeSessionSandboxManager(sandbox),
        runtime_environment_resolver=FakeRuntimeEnvironmentResolver(calls=[]),
    )

    try:
        await sandbox.write_file(f"{sandbox.workspace_root}/script.txt", "alpha beta")
        edit_result = await executor.execute_tool_call(
            prepared=prepared,
            request=PiToolExecutionRequest(
                tool_call_id="tool_edit",
                tool_name="edit",
                raw_arguments={
                    "filePath": "script.txt",
                    "oldText": "alpha",
                    "newText": "gamma",
                },
                args={
                    "filePath": "script.txt",
                    "oldText": "alpha",
                    "newText": "gamma",
                },
            ),
        )
        bash_result = await executor.execute_tool_call(
            prepared=prepared,
            request=PiToolExecutionRequest(
                tool_call_id="tool_bash",
                tool_name="bash",
                raw_arguments={
                    "command": "printf '%s\\n' \"$TEST_ENV\" && cat script.txt"
                },
                args={"command": "printf '%s\\n' \"$TEST_ENV\" && cat script.txt"},
            ),
        )
    finally:
        await sandbox.close()

    assert edit_result.is_error is False
    assert edit_result.result == {
        "content": [{"type": "text", "text": "Edited script.txt"}],
        "details": {"filePath": "script.txt", "replaceAll": False},
    }
    assert bash_result.is_error is False
    assert bash_result.result == {
        "content": [{"type": "text", "text": "1\ngamma beta"}],
        "details": {
            "command": "printf '%s\\n' \"$TEST_ENV\" && cat script.txt",
            "exitCode": 0,
            "stdout": "1\ngamma beta",
            "stderr": "",
        },
    }


@pytest.mark.asyncio
async def test_pi_tool_sandbox_executor_rejects_workspace_escape_paths() -> None:
    provider = LocalRuntimeSandboxProvider()
    sandbox = await provider.create_sandbox(
        session_id="sess_123",
        message_id="msg_123",
        attempt=1,
        envs={},
        metadata={},
        timeout_seconds=60,
    )
    prepared = _build_prepared()
    executor = PiToolSandboxExecutor(
        session_sandbox_manager=FakeSessionSandboxManager(sandbox),
        runtime_environment_resolver=FakeRuntimeEnvironmentResolver(calls=[]),
    )

    try:
        result = await executor.execute_tool_call(
            prepared=prepared,
            request=PiToolExecutionRequest(
                tool_call_id="tool_escape",
                tool_name="read",
                raw_arguments={"filePath": "../secret.txt"},
                args={"filePath": "../secret.txt"},
            ),
        )
    finally:
        await sandbox.close()

    assert result.is_error is True
    assert result.result == {
        "content": [
            {
                "type": "text",
                "text": "Managed PI tool paths must stay within the workspace.",
            }
        ],
        "details": {
            "error": "Managed PI tool paths must stay within the workspace.",
        },
    }
