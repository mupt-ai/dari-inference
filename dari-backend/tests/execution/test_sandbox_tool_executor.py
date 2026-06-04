from __future__ import annotations

import json
from dataclasses import dataclass, replace
import shutil
import subprocess
from types import SimpleNamespace

import pytest

from agent_host.contracts import (
    RuntimeToolExecutionContext,
    RuntimeManagedCustomTool,
    RuntimeToolCallRequest,
    PreparedSessionExecution,
)
from agent_host.contracts.helpers.json_payloads import utf8_size
from agent_host.execution import (
    LocalRuntimeSandboxProvider,
    SandboxToolExecutor,
    SessionSandboxAcquireResult,
    build_managed_source_bundle_root,
)
from agent_host.execution.pi import tool_payload_refs as tool_payload_refs_module
from agent_host.execution.pi.snapshot_store import ObjectStorePiWorkflowSnapshotStore
from agent_host.execution.tools.sandbox_executor import (
    ManagedCustomToolExecutionError,
    _custom_tool_process_error,
)
from agent_host.execution.tools import sandbox_executor as sandbox_tool_executor_module
from agent_host.execution.tools import telemetry as tool_telemetry_module
from agent_host.execution.storage.object_store import InMemoryObjectStore


@dataclass(slots=True)
class FakeRuntimeEnvironmentResolver:
    calls: list[str]

    async def build_sandbox_environment(self, session_id: str) -> dict[str, str]:
        self.calls.append(session_id)
        return {"TEST_ENV": "1"}


class FakeSessionSandboxManager:
    def __init__(self, sandbox) -> None:
        self._sandbox = sandbox
        self.calls: list[tuple[PreparedSessionExecution, dict[str, str]]] = []

    async def acquire_for_prepared_execution(
        self,
        prepared: PreparedSessionExecution,
        *,
        runtime_environment: dict[str, str],
    ) -> SessionSandboxAcquireResult:
        self.calls.append((prepared, runtime_environment))
        return SessionSandboxAcquireResult(
            session_sandbox_id="ssbx_123",
            sandbox=self._sandbox,
            provisioned=False,
        )


class FakeDualPathSessionSandboxManager(FakeSessionSandboxManager):
    def __init__(self, sandbox) -> None:
        super().__init__(sandbox)
        self.tool_execution_calls: list[tuple[object, dict[str, str]]] = []

    async def acquire_for_tool_execution(
        self,
        tool_context,
        *,
        runtime_environment: dict[str, str],
    ) -> SessionSandboxAcquireResult:
        self.tool_execution_calls.append((tool_context, runtime_environment))
        return SessionSandboxAcquireResult(
            session_sandbox_id="ssbx_tool",
            sandbox=self._sandbox,
            provisioned=False,
        )


def _build_prepared() -> PreparedSessionExecution:
    return PreparedSessionExecution(
        session_id="sess_123",
        message_id="msg_123",
        attempt=1,
        version_id="ver_123",
        harness_kind="pi",
        harness_protocol="dari-runtime-v1",
        message_parts=[{"type": "text", "text": "hello"}],
        version_runtime_metadata_json={"agent_host": {"execution_backend": "sandbox"}},
        session_sandbox_id="ssbx_123",
    )


def _build_managed_custom_tool(
    *, runtime: str, handler: str
) -> RuntimeManagedCustomTool:
    return RuntimeManagedCustomTool(
        name="repo_search",
        description="Search the repository for matching content.",
        input_schema_json={"type": "object"},
        runtime=runtime,
        handler=handler,
    )


def _managed_source_bundle_root(sandbox) -> str:
    return build_managed_source_bundle_root(sandbox.workspace_root)


def _supports_local_typescript_runtime() -> bool:
    if shutil.which("tsx") is not None:
        return True
    node_path = shutil.which("node")
    if node_path is None:
        return False
    try:
        completed = subprocess.run(
            [node_path, "--experimental-strip-types", "-e", ""],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return False
    return completed.returncode == 0


def _custom_tool_output_path(sandbox, tool_call_id: str) -> str:
    return (
        f"{sandbox.workspace_root}/.dari/agent-resources/custom-tool-results/"
        f"{tool_call_id}.json"
    )


def _command_result(
    *,
    exit_code: int,
    stdout: str = "",
    stderr: str = "",
    error: str | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        exit_code=exit_code,
        stdout=stdout,
        stderr=stderr,
        error=error,
    )


def _is_cleanup_command(command: tuple[str, ...]) -> bool:
    return (
        len(command) == 3
        and command[0] == "sh"
        and command[1] == "-c"
        and command[2].startswith("rm -f ")
    )


def _is_custom_tool_command(command: tuple[str, ...]) -> bool:
    return command[0] == "python3" or (
        len(command) == 3
        and command[0] == "sh"
        and command[1] == "-lc"
        and "custom-tool-runners" in command[2]
    )


class ScriptedCustomToolSandbox:
    def __init__(
        self,
        sandbox,
        *,
        tool_command_handler=None,
        cleanup_failure_calls: tuple[int, ...] = (),
    ) -> None:
        self._sandbox = sandbox
        self._tool_command_handler = tool_command_handler
        self._cleanup_failure_calls = set(cleanup_failure_calls)
        self._cleanup_calls = 0
        self.sandbox_id = sandbox.sandbox_id
        self.backend_name = sandbox.backend_name
        self.bundle_root = sandbox.bundle_root
        self.workspace_root = sandbox.workspace_root

    async def run_command(
        self,
        *,
        command: tuple[str, ...],
        envs: dict[str, str],
        timeout_seconds: float,
        stdin_text: str | None = None,
    ) -> SimpleNamespace:
        if _is_cleanup_command(command):
            self._cleanup_calls += 1
            if self._cleanup_calls in self._cleanup_failure_calls:
                raise RuntimeError("cleanup failed")
        if self._tool_command_handler is not None and _is_custom_tool_command(command):
            return await self._tool_command_handler(
                self,
                command=command,
                envs=envs,
                timeout_seconds=timeout_seconds,
                stdin_text=stdin_text,
            )
        return await self._sandbox.run_command(
            command=command,
            envs=envs,
            timeout_seconds=timeout_seconds,
            stdin_text=stdin_text,
        )

    async def path_exists(self, path: str) -> bool:
        return await self._sandbox.path_exists(path)

    async def make_dir(self, path: str) -> bool:
        return await self._sandbox.make_dir(path)

    async def read_file(self, path: str) -> bytes:
        return await self._sandbox.read_file(path)

    async def write_file(self, path: str, data: bytes | str) -> None:
        await self._sandbox.write_file(path, data)

    async def close(self) -> None:
        await self._sandbox.close()

    async def pause(self) -> None:
        await self._sandbox.pause()


@pytest.mark.asyncio
async def test_sandbox_tool_executor_reads_and_writes_workspace_files() -> None:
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
    executor = SandboxToolExecutor(
        session_sandbox_manager=sandbox_manager,
        runtime_environment_resolver=env_resolver,
    )

    try:
        write_result = await executor.execute_tool_call(
            prepared=prepared,
            request=RuntimeToolCallRequest(
                tool_call_id="tool_write",
                tool_name="write",
                raw_arguments={"filePath": "notes.txt", "content": "hello"},
                args={"filePath": "notes.txt", "content": "hello"},
            ),
        )
        read_result = await executor.execute_tool_call(
            prepared=prepared,
            request=RuntimeToolCallRequest(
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
    assert sandbox_manager.calls == [
        (prepared, {"TEST_ENV": "1"}),
        (prepared, {"TEST_ENV": "1"}),
    ]


@pytest.mark.asyncio
async def test_sandbox_tool_executor_accepts_absolute_path_args_for_read_and_write() -> (
    None
):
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
    executor = SandboxToolExecutor(
        session_sandbox_manager=FakeSessionSandboxManager(sandbox),
        runtime_environment_resolver=FakeRuntimeEnvironmentResolver(calls=[]),
    )

    absolute_path = f"{sandbox.workspace_root}/notes.txt"
    try:
        write_result = await executor.execute_tool_call(
            prepared=prepared,
            request=RuntimeToolCallRequest(
                tool_call_id="tool_write_path",
                tool_name="write",
                raw_arguments={"path": absolute_path, "content": "hello"},
                args={"path": absolute_path, "content": "hello"},
            ),
        )
        read_result = await executor.execute_tool_call(
            prepared=prepared,
            request=RuntimeToolCallRequest(
                tool_call_id="tool_read_path",
                tool_name="read",
                raw_arguments={"path": absolute_path},
                args={"path": absolute_path},
            ),
        )
    finally:
        await sandbox.close()

    assert write_result.is_error is False
    assert read_result.is_error is False
    assert write_result.result["details"] == {
        "filePath": absolute_path,
        "bytesWritten": 5,
    }
    assert read_result.result["details"] == {
        "filePath": absolute_path,
        "sizeBytes": 5,
    }


@pytest.mark.asyncio
async def test_sandbox_tool_executor_prefers_prepared_acquisition_when_available() -> (
    None
):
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
    sandbox_manager = FakeDualPathSessionSandboxManager(sandbox)
    executor = SandboxToolExecutor(
        session_sandbox_manager=sandbox_manager,
        runtime_environment_resolver=env_resolver,
    )

    try:
        await executor.acquire_session_sandbox(prepared=prepared)
    finally:
        await sandbox.close()

    assert sandbox_manager.calls == [(prepared, {"TEST_ENV": "1"})]
    assert sandbox_manager.tool_execution_calls == []


@pytest.mark.asyncio
async def test_sandbox_tool_executor_edits_and_runs_bash() -> None:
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
    executor = SandboxToolExecutor(
        session_sandbox_manager=FakeSessionSandboxManager(sandbox),
        runtime_environment_resolver=FakeRuntimeEnvironmentResolver(calls=[]),
    )

    # Use absolute path in the bash command so the test does not depend on
    # `bash -lc`'s working directory, which profile scripts on some Linux
    # images can change out from under us.
    script_path = f"{sandbox.workspace_root}/script.txt"
    bash_command = f"printf '%s\\n' \"$TEST_ENV\" && cat {script_path}"
    try:
        await sandbox.write_file(script_path, "alpha beta")
        edit_result = await executor.execute_tool_call(
            prepared=prepared,
            request=RuntimeToolCallRequest(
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
            request=RuntimeToolCallRequest(
                tool_call_id="tool_bash",
                tool_name="bash",
                raw_arguments={"command": bash_command},
                args={"command": bash_command},
            ),
        )
    finally:
        await sandbox.close()

    assert edit_result.is_error is False
    assert edit_result.result == {
        "content": [{"type": "text", "text": "Edited script.txt"}],
        "details": {
            "filePath": "script.txt",
            "replaceAll": False,
            "editCount": 1,
        },
    }
    assert bash_result.is_error is False
    assert bash_result.result == {
        "content": [{"type": "text", "text": "1\ngamma beta"}],
        "details": {
            "command": bash_command,
            "exitCode": 0,
            "stdout": "1\ngamma beta",
            "stderr": "",
        },
    }


@pytest.mark.asyncio
async def test_sandbox_tool_executor_stores_large_bash_output_by_ref_for_temporal() -> (
    None
):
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
    snapshot_store = ObjectStorePiWorkflowSnapshotStore(
        object_store=InMemoryObjectStore(),
        bucket="pi-snapshots",
    )
    executor = SandboxToolExecutor(
        session_sandbox_manager=FakeSessionSandboxManager(sandbox),
        runtime_environment_resolver=FakeRuntimeEnvironmentResolver(calls=[]),
        snapshot_store=snapshot_store,
    )
    output_chars = sandbox_tool_executor_module._MAX_TOOL_TEXT_BYTES + 100
    command = f"python3 -c 'print(\"x\" * {output_chars})'"

    try:
        bash_result = await executor.execute_tool_call(
            prepared=prepared,
            request=RuntimeToolCallRequest(
                tool_call_id="tool_bash_large",
                tool_name="bash",
                raw_arguments={"command": command},
                args={"command": command},
            ),
        )
        saved_stdout = await sandbox.read_file(
            f"{sandbox.workspace_root}/.dari/agent-resources/tool-outputs/tool_bash_large-stdout.txt"
        )
        resolved_input = await tool_payload_refs_module.resolve_tool_result_refs(
            snapshot_store=snapshot_store,
            payload={
                "type": "tool_result",
                "callId": "tool_bash_large",
                "result": bash_result.result,
                "isError": False,
            },
        )
    finally:
        await sandbox.close()

    full_result = resolved_input["result"]
    assert bash_result.is_error is False
    assert isinstance(bash_result.result, dict)
    assert len(json.dumps(bash_result.result).encode("utf-8")) < 12 * 1024
    ref = bash_result.result["_dariRef"]
    assert ref["preview"].startswith("x" * 100)
    assert ref["originalBytes"] > output_chars
    assert ref["objectKey"].startswith(
        "session-runtimes/pi/sess_123/tool-results/tool_bash_large/"
    )
    assert full_result["details"]["stdoutTruncated"] is True
    assert full_result["details"]["stdoutBytes"] > output_chars
    assert (
        full_result["details"]["stdoutPath"]
        == ".dari/agent-resources/tool-outputs/tool_bash_large-stdout.txt"
    )
    assert full_result["details"]["stdout"].startswith("x" * 100)
    assert "Output truncated by Dari" in full_result["details"]["stdout"]
    assert full_result["content"][0]["text"].startswith("x" * 100)
    assert "Output truncated by Dari" in full_result["content"][0]["text"]
    assert "Full output saved in the workspace" in full_result["content"][0]["text"]
    assert (
        utf8_size(full_result["details"]["stdout"])
        <= sandbox_tool_executor_module._MAX_TOOL_TEXT_BYTES
    )
    assert (
        utf8_size(full_result["content"][0]["text"])
        <= sandbox_tool_executor_module._MAX_TOOL_TEXT_BYTES
    )
    assert saved_stdout.decode("utf-8").startswith("x" * output_chars)
    assert resolved_input["result"] == full_result
    assert not await sandbox.path_exists(
        f"{sandbox.workspace_root}/.dari/agent-resources/tool-results/tool_bash_large.json"
    )


@pytest.mark.asyncio
async def test_sandbox_tool_executor_preserves_saved_output_path_for_large_bash_error() -> (
    None
):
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
    executor = SandboxToolExecutor(
        session_sandbox_manager=FakeSessionSandboxManager(sandbox),
        runtime_environment_resolver=FakeRuntimeEnvironmentResolver(calls=[]),
    )
    output_chars = sandbox_tool_executor_module._MAX_TOOL_TEXT_BYTES + 100
    command = (
        "python3 -c 'import sys; "
        f'sys.stderr.write("e" * {output_chars}); sys.exit(7)\''
    )

    try:
        bash_result = await executor.execute_tool_call(
            prepared=prepared,
            request=RuntimeToolCallRequest(
                tool_call_id="tool_bash_large_error",
                tool_name="bash",
                raw_arguments={"command": command},
                args={"command": command},
            ),
        )
        saved_stderr = await sandbox.read_file(
            f"{sandbox.workspace_root}/.dari/agent-resources/tool-outputs/"
            "tool_bash_large_error-stderr.txt"
        )
    finally:
        await sandbox.close()

    assert bash_result.is_error is True
    assert isinstance(bash_result.result, dict)
    text = bash_result.result["content"][0]["text"]
    error_detail = bash_result.result["details"]["error"]
    saved_message = (
        "Full output saved in the workspace (read it if needed): "
        "stderr: .dari/agent-resources/tool-outputs/"
        "tool_bash_large_error-stderr.txt"
    )
    assert text == error_detail
    assert text.startswith("e" * 100)
    assert "Output truncated by Dari" in text
    assert saved_message in text
    assert (
        len(text.encode("utf-8")) <= sandbox_tool_executor_module._MAX_TOOL_TEXT_BYTES
    )
    assert saved_stderr.decode("utf-8") == "e" * output_chars


@pytest.mark.asyncio
async def test_tool_result_ref_store_resolves_many_small_values() -> None:
    snapshot_store = ObjectStorePiWorkflowSnapshotStore(
        object_store=InMemoryObjectStore(),
        bucket="pi-snapshots",
    )
    result = {
        "content": [{"type": "text", "text": "small preview"}],
        "details": {"rows": ["x" * 100 for _ in range(4000)]},
    }

    stored_by_ref = (
        await tool_payload_refs_module.store_tool_result_by_ref_for_temporal(
            snapshot_store=snapshot_store,
            session_id="sess_123",
            tool_call_id="tool_many_values",
            result=result,
        )
    )
    resolved = await tool_payload_refs_module.resolve_tool_result_refs(
        snapshot_store=snapshot_store,
        payload=stored_by_ref,
    )

    assert stored_by_ref != result
    ref = stored_by_ref["_dariRef"]
    assert ref["objectKey"].startswith(
        "session-runtimes/pi/sess_123/tool-results/tool_many_values/"
    )
    assert ref["originalBytes"] > 32 * 1024
    assert ref["preview"] == "small preview"
    assert len(json.dumps(stored_by_ref).encode("utf-8")) < 12 * 1024
    assert resolved == result


@pytest.mark.asyncio
async def test_sandbox_tool_executor_accepts_runtime_edit_shape() -> None:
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
    executor = SandboxToolExecutor(
        session_sandbox_manager=FakeSessionSandboxManager(sandbox),
        runtime_environment_resolver=FakeRuntimeEnvironmentResolver(calls=[]),
    )

    try:
        await sandbox.write_file(f"{sandbox.workspace_root}/script.txt", "alpha beta")
        edit_result = await executor.execute_tool_call(
            prepared=prepared,
            request=RuntimeToolCallRequest(
                tool_call_id="tool_edit_path",
                tool_name="edit",
                raw_arguments={
                    "path": "script.txt",
                    "edits": [{"oldText": "alpha", "newText": "gamma"}],
                },
                args={
                    "path": "script.txt",
                    "edits": [{"oldText": "alpha", "newText": "gamma"}],
                },
            ),
        )
        updated = (
            await sandbox.read_file(f"{sandbox.workspace_root}/script.txt")
        ).decode("utf-8")
    finally:
        await sandbox.close()

    assert edit_result.is_error is False
    assert updated == "gamma beta"
    assert edit_result.result["details"] == {
        "filePath": "script.txt",
        "replaceAll": False,
        "editCount": 1,
    }


@pytest.mark.asyncio
async def test_sandbox_tool_executor_uses_bash_for_shell_wrapped_tools() -> None:
    class RecordingSandbox:
        workspace_root = "/workspace"

        def __init__(self) -> None:
            self.commands: list[tuple[tuple[str, ...], dict[str, str], float]] = []

        async def run_command(
            self,
            *,
            command: tuple[str, ...],
            envs: dict[str, str],
            timeout_seconds: float,
            stdin_text: str | None = None,
        ) -> SimpleNamespace:
            del stdin_text
            self.commands.append((command, envs, timeout_seconds))
            return SimpleNamespace(
                exit_code=0,
                stdout="ok",
                stderr="",
                error=None,
            )

    sandbox = RecordingSandbox()
    prepared = _build_prepared()
    executor = SandboxToolExecutor(
        session_sandbox_manager=FakeSessionSandboxManager(sandbox),
        runtime_environment_resolver=FakeRuntimeEnvironmentResolver(calls=[]),
    )

    bash_result = await executor.execute_tool_call(
        prepared=prepared,
        request=RuntimeToolCallRequest(
            tool_call_id="tool_bash_shell",
            tool_name="bash",
            raw_arguments={"command": "printf ok", "timeout": 7},
            args={"command": "printf ok", "timeout": 7},
        ),
    )
    grep_result = await executor.execute_tool_call(
        prepared=prepared,
        request=RuntimeToolCallRequest(
            tool_call_id="tool_grep_shell",
            tool_name="grep",
            raw_arguments={"pattern": "needle", "path": "src"},
            args={"pattern": "needle", "path": "src"},
        ),
    )

    assert bash_result.is_error is False
    assert grep_result.is_error is False
    assert sandbox.commands[0][0] == ("bash", "-lc", "printf ok")
    assert sandbox.commands[1][0] == (
        "bash",
        "-lc",
        "command -v rg >/dev/null 2>&1 && rg -n -- needle src || grep -R -n -- needle src",
    )
    assert sandbox.commands[0][1] == {"TEST_ENV": "1"}
    assert sandbox.commands[1][1] == {"TEST_ENV": "1"}
    assert sandbox.commands[0][2] == 7


@pytest.mark.asyncio
async def test_sandbox_tool_executor_allows_absolute_paths_outside_workspace() -> None:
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
    executor = SandboxToolExecutor(
        session_sandbox_manager=FakeSessionSandboxManager(sandbox),
        runtime_environment_resolver=FakeRuntimeEnvironmentResolver(calls=[]),
    )
    absolute_path = f"/tmp/{sandbox.sandbox_id}-README.md"

    try:
        write_result = await executor.execute_tool_call(
            prepared=prepared,
            request=RuntimeToolCallRequest(
                tool_call_id="tool_absolute_write",
                tool_name="write",
                raw_arguments={"filePath": absolute_path, "content": "alpha"},
                args={"filePath": absolute_path, "content": "alpha"},
            ),
        )
        edit_result = await executor.execute_tool_call(
            prepared=prepared,
            request=RuntimeToolCallRequest(
                tool_call_id="tool_absolute_edit",
                tool_name="edit",
                raw_arguments={
                    "filePath": absolute_path,
                    "oldText": "alpha",
                    "newText": "beta",
                },
                args={
                    "filePath": absolute_path,
                    "oldText": "alpha",
                    "newText": "beta",
                },
            ),
        )
        read_result = await executor.execute_tool_call(
            prepared=prepared,
            request=RuntimeToolCallRequest(
                tool_call_id="tool_absolute_read",
                tool_name="read",
                raw_arguments={"filePath": absolute_path},
                args={"filePath": absolute_path},
            ),
        )
    finally:
        await sandbox.run_command(
            command=("rm", "-f", absolute_path),
            envs={},
            timeout_seconds=10,
        )
        await sandbox.close()

    assert write_result.is_error is False
    assert edit_result.is_error is False
    assert read_result.is_error is False
    assert read_result.result == {
        "content": [{"type": "text", "text": "beta"}],
        "details": {"filePath": absolute_path, "sizeBytes": 4},
    }


@pytest.mark.asyncio
async def test_sandbox_tool_executor_allows_source_bundle_write_and_edit() -> None:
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
    executor = SandboxToolExecutor(
        session_sandbox_manager=FakeSessionSandboxManager(sandbox),
        runtime_environment_resolver=FakeRuntimeEnvironmentResolver(calls=[]),
    )

    relative_path = ".dari/agent-resources/source-bundle/skills/review/SKILL.md"
    absolute_path = f"{sandbox.workspace_root}/{relative_path}"
    try:
        write_result = await executor.execute_tool_call(
            prepared=prepared,
            request=RuntimeToolCallRequest(
                tool_call_id="tool_source_bundle_write",
                tool_name="write",
                raw_arguments={"filePath": relative_path, "content": "mutate"},
                args={"filePath": relative_path, "content": "mutate"},
            ),
        )
        edit_result = await executor.execute_tool_call(
            prepared=prepared,
            request=RuntimeToolCallRequest(
                tool_call_id="tool_source_bundle_absolute_edit",
                tool_name="edit",
                raw_arguments={
                    "filePath": absolute_path,
                    "oldText": "mutate",
                    "newText": "mutated",
                },
                args={
                    "filePath": absolute_path,
                    "oldText": "mutate",
                    "newText": "mutated",
                },
            ),
        )
        final_content = (
            await sandbox.read_file(f"{sandbox.workspace_root}/{relative_path}")
        ).decode("utf-8")
    finally:
        await sandbox.close()

    assert write_result.is_error is False
    assert write_result.result == {
        "content": [{"type": "text", "text": f"Wrote {relative_path}"}],
        "details": {"filePath": relative_path, "bytesWritten": 6},
    }
    assert edit_result.is_error is False
    assert edit_result.result == {
        "content": [{"type": "text", "text": f"Edited {absolute_path}"}],
        "details": {
            "filePath": absolute_path,
            "replaceAll": False,
            "editCount": 1,
        },
    }
    assert final_content == "mutated"


@pytest.mark.asyncio
async def test_sandbox_tool_executor_runs_python_custom_tools_in_sandbox() -> None:
    provider = LocalRuntimeSandboxProvider()
    sandbox = await provider.create_sandbox(
        session_id="sess_123",
        message_id="msg_123",
        attempt=1,
        envs={},
        metadata={},
        timeout_seconds=60,
    )
    prepared = replace(
        _build_prepared(),
        managed_custom_tools=(
            _build_managed_custom_tool(
                runtime="python",
                handler="tools/repo_search/handler.py:main",
            ),
        ),
    )
    executor = SandboxToolExecutor(
        session_sandbox_manager=FakeSessionSandboxManager(sandbox),
        runtime_environment_resolver=FakeRuntimeEnvironmentResolver(calls=[]),
    )
    output_path = _custom_tool_output_path(sandbox, "tool_custom_python")
    custom_tool_bundle_root = _managed_source_bundle_root(sandbox)
    await sandbox.write_file(
        f"{custom_tool_bundle_root}/tools/repo_search/handler.py",
        (
            "def main(input):\n"
            "    return {'matches': [input['query']], 'env': 'TEST_ENV' in __import__('os').environ}\n"
        ),
    )
    await sandbox.write_file(
        f"{custom_tool_bundle_root}/tools/repo_search/input.schema.json",
        '{"type":"object","properties":{"query":{"type":"string"}}}',
    )

    try:
        result = await executor.execute_tool_call(
            prepared=prepared,
            request=RuntimeToolCallRequest(
                tool_call_id="tool_custom_python",
                tool_name="repo_search",
                raw_arguments={"query": "needle"},
                args={"query": "needle"},
            ),
        )
        output_exists = await sandbox.path_exists(output_path)
    finally:
        await sandbox.close()

    assert result.is_error is False
    assert output_exists is False
    assert result.result == {
        "content": [
            {
                "type": "text",
                "text": '{"env": true, "matches": ["needle"]}',
            }
        ],
        "details": {
            "output": {"matches": ["needle"], "env": True},
        },
    }


@pytest.mark.asyncio
async def test_sandbox_tool_executor_runs_python_custom_tools_with_relative_imports() -> (
    None
):
    provider = LocalRuntimeSandboxProvider()
    sandbox = await provider.create_sandbox(
        session_id="sess_123",
        message_id="msg_123",
        attempt=1,
        envs={},
        metadata={},
        timeout_seconds=60,
    )
    prepared = replace(
        _build_prepared(),
        managed_custom_tools=(
            _build_managed_custom_tool(
                runtime="python",
                handler="tools/repo_search/handler.py:main",
            ),
        ),
    )
    executor = SandboxToolExecutor(
        session_sandbox_manager=FakeSessionSandboxManager(sandbox),
        runtime_environment_resolver=FakeRuntimeEnvironmentResolver(calls=[]),
    )
    custom_tool_bundle_root = _managed_source_bundle_root(sandbox)
    await sandbox.write_file(
        f"{custom_tool_bundle_root}/tools/repo_search/handler.py",
        (
            "from .helpers import build_matches\n\n"
            "def main(input):\n"
            "    return {'matches': build_matches(input['query'])}\n"
        ),
    )
    await sandbox.write_file(
        f"{custom_tool_bundle_root}/tools/repo_search/helpers.py",
        "def build_matches(query):\n    return [query, query.upper()]\n",
    )
    await sandbox.write_file(
        f"{custom_tool_bundle_root}/tools/repo_search/input.schema.json",
        '{"type":"object","properties":{"query":{"type":"string"}}}',
    )

    try:
        result = await executor.execute_tool_call(
            prepared=prepared,
            request=RuntimeToolCallRequest(
                tool_call_id="tool_custom_python_relative_import",
                tool_name="repo_search",
                raw_arguments={"query": "needle"},
                args={"query": "needle"},
            ),
        )
    finally:
        await sandbox.close()

    assert result.is_error is False
    assert result.result == {
        "content": [
            {
                "type": "text",
                "text": '{"matches": ["needle", "NEEDLE"]}',
            }
        ],
        "details": {
            "output": {"matches": ["needle", "NEEDLE"]},
        },
    }


@pytest.mark.asyncio
async def test_sandbox_tool_executor_runs_typescript_custom_tools_in_sandbox() -> None:
    if not _supports_local_typescript_runtime():
        pytest.skip(
            "Local sandbox TypeScript execution requires tsx or node "
            "--experimental-strip-types support."
        )
    provider = LocalRuntimeSandboxProvider()
    sandbox = await provider.create_sandbox(
        session_id="sess_123",
        message_id="msg_123",
        attempt=1,
        envs={},
        metadata={},
        timeout_seconds=60,
    )
    prepared = replace(
        _build_prepared(),
        managed_custom_tools=(
            _build_managed_custom_tool(
                runtime="typescript",
                handler="tools/repo_search/handler.ts:main",
            ),
        ),
    )
    executor = SandboxToolExecutor(
        session_sandbox_manager=FakeSessionSandboxManager(sandbox),
        runtime_environment_resolver=FakeRuntimeEnvironmentResolver(calls=[]),
    )
    output_path = _custom_tool_output_path(sandbox, "tool_custom_typescript")
    custom_tool_bundle_root = _managed_source_bundle_root(sandbox)
    await sandbox.write_file(
        f"{custom_tool_bundle_root}/tools/repo_search/handler.ts",
        (
            "export async function main(input: {query: string}) {\n"
            "  return { matches: [input.query], runtime: 'typescript' };\n"
            "}\n"
        ),
    )
    await sandbox.write_file(
        f"{custom_tool_bundle_root}/tools/repo_search/input.schema.json",
        '{"type":"object","properties":{"query":{"type":"string"}}}',
    )

    try:
        result = await executor.execute_tool_call(
            prepared=prepared,
            request=RuntimeToolCallRequest(
                tool_call_id="tool_custom_typescript",
                tool_name="repo_search",
                raw_arguments={"query": "needle"},
                args={"query": "needle"},
            ),
        )
        output_exists = await sandbox.path_exists(output_path)
    finally:
        await sandbox.close()

    assert result.is_error is False
    assert output_exists is False
    assert result.result == {
        "content": [
            {
                "type": "text",
                "text": '{"matches": ["needle"], "runtime": "typescript"}',
            }
        ],
        "details": {
            "output": {"matches": ["needle"], "runtime": "typescript"},
        },
    }


@pytest.mark.asyncio
async def test_sandbox_tool_executor_cleans_up_custom_tool_result_file_after_process_failure() -> (
    None
):
    provider = LocalRuntimeSandboxProvider()
    base_sandbox = await provider.create_sandbox(
        session_id="sess_123",
        message_id="msg_123",
        attempt=1,
        envs={},
        metadata={},
        timeout_seconds=60,
    )

    async def tool_command_handler(
        sandbox,
        *,
        command: tuple[str, ...],
        envs: dict[str, str],
        timeout_seconds: float,
        stdin_text: str | None = None,
    ) -> SimpleNamespace:
        del command, timeout_seconds, stdin_text
        await sandbox.write_file(
            envs["DARI_TOOL_OUTPUT_PATH"],
            json.dumps({"result": {"stale": True}}),
        )
        return _command_result(exit_code=1, stderr="boom")

    sandbox = ScriptedCustomToolSandbox(
        base_sandbox,
        tool_command_handler=tool_command_handler,
    )
    prepared = replace(
        _build_prepared(),
        managed_custom_tools=(
            _build_managed_custom_tool(
                runtime="python",
                handler="tools/repo_search/handler.py:main",
            ),
        ),
    )
    executor = SandboxToolExecutor(
        session_sandbox_manager=FakeSessionSandboxManager(sandbox),
        runtime_environment_resolver=FakeRuntimeEnvironmentResolver(calls=[]),
    )
    output_path = _custom_tool_output_path(sandbox, "tool_custom_python_failure")

    try:
        result = await executor.execute_tool_call(
            prepared=prepared,
            request=RuntimeToolCallRequest(
                tool_call_id="tool_custom_python_failure",
                tool_name="repo_search",
                raw_arguments={"query": "needle"},
                args={"query": "needle"},
            ),
        )
        output_exists = await sandbox.path_exists(output_path)
    finally:
        await sandbox.close()

    assert result.is_error is True
    assert output_exists is False
    assert result.result == {
        "content": [{"type": "text", "text": "boom"}],
        "details": {"error": "boom"},
    }


@pytest.mark.asyncio
async def test_sandbox_tool_executor_cleans_up_custom_tool_result_file_when_output_is_missing() -> (
    None
):
    provider = LocalRuntimeSandboxProvider()
    base_sandbox = await provider.create_sandbox(
        session_id="sess_123",
        message_id="msg_123",
        attempt=1,
        envs={},
        metadata={},
        timeout_seconds=60,
    )

    async def tool_command_handler(
        sandbox,
        *,
        command: tuple[str, ...],
        envs: dict[str, str],
        timeout_seconds: float,
        stdin_text: str | None = None,
    ) -> SimpleNamespace:
        del sandbox, command, envs, timeout_seconds, stdin_text
        return _command_result(exit_code=0)

    sandbox = ScriptedCustomToolSandbox(
        base_sandbox,
        tool_command_handler=tool_command_handler,
    )
    prepared = replace(
        _build_prepared(),
        managed_custom_tools=(
            _build_managed_custom_tool(
                runtime="python",
                handler="tools/repo_search/handler.py:main",
            ),
        ),
    )
    executor = SandboxToolExecutor(
        session_sandbox_manager=FakeSessionSandboxManager(sandbox),
        runtime_environment_resolver=FakeRuntimeEnvironmentResolver(calls=[]),
    )
    output_path = _custom_tool_output_path(sandbox, "tool_custom_python_missing_output")

    try:
        result = await executor.execute_tool_call(
            prepared=prepared,
            request=RuntimeToolCallRequest(
                tool_call_id="tool_custom_python_missing_output",
                tool_name="repo_search",
                raw_arguments={"query": "needle"},
                args={"query": "needle"},
            ),
        )
        output_exists = await sandbox.path_exists(output_path)
    finally:
        await sandbox.close()

    assert result.is_error is True
    assert output_exists is False
    assert result.result == {
        "content": [
            {
                "type": "text",
                "text": (
                    "Managed custom tool 'repo_search' completed without writing "
                    "an output envelope."
                ),
            }
        ],
        "details": {
            "error": (
                "Managed custom tool 'repo_search' completed without writing "
                "an output envelope."
            )
        },
    }


@pytest.mark.asyncio
async def test_sandbox_tool_executor_cleans_up_custom_tool_result_file_when_output_is_invalid_json() -> (
    None
):
    provider = LocalRuntimeSandboxProvider()
    base_sandbox = await provider.create_sandbox(
        session_id="sess_123",
        message_id="msg_123",
        attempt=1,
        envs={},
        metadata={},
        timeout_seconds=60,
    )

    async def tool_command_handler(
        sandbox,
        *,
        command: tuple[str, ...],
        envs: dict[str, str],
        timeout_seconds: float,
        stdin_text: str | None = None,
    ) -> SimpleNamespace:
        del command, timeout_seconds, stdin_text
        await sandbox.write_file(envs["DARI_TOOL_OUTPUT_PATH"], "not json")
        return _command_result(exit_code=0)

    sandbox = ScriptedCustomToolSandbox(
        base_sandbox,
        tool_command_handler=tool_command_handler,
    )
    prepared = replace(
        _build_prepared(),
        managed_custom_tools=(
            _build_managed_custom_tool(
                runtime="python",
                handler="tools/repo_search/handler.py:main",
            ),
        ),
    )
    executor = SandboxToolExecutor(
        session_sandbox_manager=FakeSessionSandboxManager(sandbox),
        runtime_environment_resolver=FakeRuntimeEnvironmentResolver(calls=[]),
    )
    output_path = _custom_tool_output_path(
        sandbox,
        "tool_custom_python_invalid_json",
    )

    try:
        result = await executor.execute_tool_call(
            prepared=prepared,
            request=RuntimeToolCallRequest(
                tool_call_id="tool_custom_python_invalid_json",
                tool_name="repo_search",
                raw_arguments={"query": "needle"},
                args={"query": "needle"},
            ),
        )
        output_exists = await sandbox.path_exists(output_path)
    finally:
        await sandbox.close()

    assert result.is_error is True
    assert output_exists is False
    assert result.result == {
        "content": [
            {
                "type": "text",
                "text": (
                    "Managed custom tool 'repo_search' wrote an invalid JSON "
                    "output envelope."
                ),
            }
        ],
        "details": {
            "error": (
                "Managed custom tool 'repo_search' wrote an invalid JSON "
                "output envelope."
            )
        },
    }


@pytest.mark.asyncio
async def test_sandbox_tool_executor_cleans_up_custom_tool_result_file_when_output_envelope_is_invalid() -> (
    None
):
    provider = LocalRuntimeSandboxProvider()
    base_sandbox = await provider.create_sandbox(
        session_id="sess_123",
        message_id="msg_123",
        attempt=1,
        envs={},
        metadata={},
        timeout_seconds=60,
    )

    async def tool_command_handler(
        sandbox,
        *,
        command: tuple[str, ...],
        envs: dict[str, str],
        timeout_seconds: float,
        stdin_text: str | None = None,
    ) -> SimpleNamespace:
        del command, timeout_seconds, stdin_text
        await sandbox.write_file(
            envs["DARI_TOOL_OUTPUT_PATH"],
            json.dumps({"unexpected": True}),
        )
        return _command_result(exit_code=0)

    sandbox = ScriptedCustomToolSandbox(
        base_sandbox,
        tool_command_handler=tool_command_handler,
    )
    prepared = replace(
        _build_prepared(),
        managed_custom_tools=(
            _build_managed_custom_tool(
                runtime="python",
                handler="tools/repo_search/handler.py:main",
            ),
        ),
    )
    executor = SandboxToolExecutor(
        session_sandbox_manager=FakeSessionSandboxManager(sandbox),
        runtime_environment_resolver=FakeRuntimeEnvironmentResolver(calls=[]),
    )
    output_path = _custom_tool_output_path(
        sandbox,
        "tool_custom_python_invalid_envelope",
    )

    try:
        result = await executor.execute_tool_call(
            prepared=prepared,
            request=RuntimeToolCallRequest(
                tool_call_id="tool_custom_python_invalid_envelope",
                tool_name="repo_search",
                raw_arguments={"query": "needle"},
                args={"query": "needle"},
            ),
        )
        output_exists = await sandbox.path_exists(output_path)
    finally:
        await sandbox.close()

    assert result.is_error is True
    assert output_exists is False
    assert result.result == {
        "content": [
            {
                "type": "text",
                "text": (
                    "Managed custom tool 'repo_search' wrote an invalid output "
                    "envelope."
                ),
            }
        ],
        "details": {
            "error": (
                "Managed custom tool 'repo_search' wrote an invalid output envelope."
            )
        },
    }


@pytest.mark.asyncio
async def test_sandbox_tool_executor_retries_invalid_custom_tool_output_after_cleanup() -> (
    None
):
    provider = LocalRuntimeSandboxProvider()
    base_sandbox = await provider.create_sandbox(
        session_id="sess_123",
        message_id="msg_123",
        attempt=1,
        envs={},
        metadata={},
        timeout_seconds=60,
    )
    attempts = 0

    async def tool_command_handler(
        sandbox,
        *,
        command: tuple[str, ...],
        envs: dict[str, str],
        timeout_seconds: float,
        stdin_text: str | None = None,
    ) -> SimpleNamespace:
        nonlocal attempts
        del command, timeout_seconds, stdin_text
        attempts += 1
        if attempts == 1:
            await sandbox.write_file(envs["DARI_TOOL_OUTPUT_PATH"], "not json")
            return _command_result(exit_code=0)
        await sandbox.write_file(
            envs["DARI_TOOL_OUTPUT_PATH"],
            json.dumps({"result": {"matches": ["needle"]}}),
        )
        return _command_result(exit_code=0)

    sandbox = ScriptedCustomToolSandbox(
        base_sandbox,
        tool_command_handler=tool_command_handler,
    )
    prepared = replace(
        _build_prepared(),
        managed_custom_tools=(
            replace(
                _build_managed_custom_tool(
                    runtime="python",
                    handler="tools/repo_search/handler.py:main",
                ),
                retries=1,
            ),
        ),
    )
    executor = SandboxToolExecutor(
        session_sandbox_manager=FakeSessionSandboxManager(sandbox),
        runtime_environment_resolver=FakeRuntimeEnvironmentResolver(calls=[]),
    )
    output_path = _custom_tool_output_path(sandbox, "tool_custom_python_retry")

    try:
        result = await executor.execute_tool_call(
            prepared=prepared,
            request=RuntimeToolCallRequest(
                tool_call_id="tool_custom_python_retry",
                tool_name="repo_search",
                raw_arguments={"query": "needle"},
                args={"query": "needle"},
            ),
        )
        output_exists = await sandbox.path_exists(output_path)
    finally:
        await sandbox.close()

    assert attempts == 1
    assert result.is_error is True
    assert output_exists is False
    assert "invalid JSON output envelope" in result.result["details"]["error"]


@pytest.mark.asyncio
async def test_sandbox_tool_executor_raise_mode_emits_event_and_raises_typed_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = LocalRuntimeSandboxProvider()
    base_sandbox = await provider.create_sandbox(
        session_id="sess_123",
        message_id="msg_123",
        attempt=1,
        envs={},
        metadata={},
        timeout_seconds=60,
    )

    async def tool_command_handler(
        sandbox,
        *,
        command: tuple[str, ...],
        envs: dict[str, str],
        timeout_seconds: float,
        stdin_text: str | None = None,
    ) -> SimpleNamespace:
        del sandbox, command, envs, timeout_seconds, stdin_text
        return _command_result(exit_code=12, stderr="boom")

    sandbox = ScriptedCustomToolSandbox(
        base_sandbox,
        tool_command_handler=tool_command_handler,
    )
    prepared = replace(
        _build_prepared(),
        managed_custom_tools=(
            _build_managed_custom_tool(
                runtime="python",
                handler="tools/repo_search/handler.py:main",
            ),
        ),
    )
    executor = SandboxToolExecutor(
        session_sandbox_manager=FakeSessionSandboxManager(sandbox),
        runtime_environment_resolver=FakeRuntimeEnvironmentResolver(calls=[]),
    )
    captured_events: list[tuple[str, dict[str, object]]] = []

    def capture_event_stub(name: str, **kwargs: object) -> None:
        properties = kwargs.get("properties")
        captured_events.append(
            (name, properties if isinstance(properties, dict) else {})
        )

    monkeypatch.setattr(
        tool_telemetry_module,
        "capture_event",
        capture_event_stub,
    )
    try:
        with pytest.raises(ManagedCustomToolExecutionError) as exc_info:
            await executor.execute_tool_call(
                prepared=prepared,
                request=RuntimeToolCallRequest(
                    tool_call_id="tool_custom_python_fail",
                    tool_name="repo_search",
                    raw_arguments={"query": "needle"},
                    args={"query": "needle"},
                ),
                raise_on_managed_custom_tool_error=True,
            )
    finally:
        await sandbox.close()
    assert exc_info.value.retryable is True
    assert captured_events
    assert captured_events[-1][0] == "tool.call"
    assert captured_events[-1][1]["status"] == "error"
    assert captured_events[-1][1]["error_type"] == "ManagedCustomToolExecutionError"


@pytest.mark.asyncio
async def test_sandbox_tool_executor_preserves_success_when_post_attempt_cleanup_fails() -> (
    None
):
    provider = LocalRuntimeSandboxProvider()
    base_sandbox = await provider.create_sandbox(
        session_id="sess_123",
        message_id="msg_123",
        attempt=1,
        envs={},
        metadata={},
        timeout_seconds=60,
    )

    async def tool_command_handler(
        sandbox,
        *,
        command: tuple[str, ...],
        envs: dict[str, str],
        timeout_seconds: float,
        stdin_text: str | None = None,
    ) -> SimpleNamespace:
        del command, timeout_seconds, stdin_text
        await sandbox.write_file(
            envs["DARI_TOOL_OUTPUT_PATH"],
            json.dumps({"result": {"matches": ["needle"]}}),
        )
        return _command_result(exit_code=0)

    sandbox = ScriptedCustomToolSandbox(
        base_sandbox,
        tool_command_handler=tool_command_handler,
        cleanup_failure_calls=(2,),
    )
    prepared = replace(
        _build_prepared(),
        managed_custom_tools=(
            _build_managed_custom_tool(
                runtime="python",
                handler="tools/repo_search/handler.py:main",
            ),
        ),
    )
    executor = SandboxToolExecutor(
        session_sandbox_manager=FakeSessionSandboxManager(sandbox),
        runtime_environment_resolver=FakeRuntimeEnvironmentResolver(calls=[]),
    )
    output_path = _custom_tool_output_path(
        sandbox,
        "tool_custom_python_cleanup_failure",
    )

    try:
        result = await executor.execute_tool_call(
            prepared=prepared,
            request=RuntimeToolCallRequest(
                tool_call_id="tool_custom_python_cleanup_failure",
                tool_name="repo_search",
                raw_arguments={"query": "needle"},
                args={"query": "needle"},
            ),
        )
        output_exists = await sandbox.path_exists(output_path)
    finally:
        await sandbox.close()

    assert result.is_error is False
    assert output_exists is True
    assert result.result == {
        "content": [
            {
                "type": "text",
                "text": '{"matches": ["needle"]}',
            }
        ],
        "details": {"output": {"matches": ["needle"]}},
    }


@pytest.mark.asyncio
async def test_sandbox_tool_executor_preserves_process_failure_when_post_attempt_cleanup_fails() -> (
    None
):
    provider = LocalRuntimeSandboxProvider()
    base_sandbox = await provider.create_sandbox(
        session_id="sess_123",
        message_id="msg_123",
        attempt=1,
        envs={},
        metadata={},
        timeout_seconds=60,
    )

    async def tool_command_handler(
        sandbox,
        *,
        command: tuple[str, ...],
        envs: dict[str, str],
        timeout_seconds: float,
        stdin_text: str | None = None,
    ) -> SimpleNamespace:
        del command, timeout_seconds, stdin_text
        await sandbox.write_file(
            envs["DARI_TOOL_OUTPUT_PATH"],
            json.dumps({"result": {"stale": True}}),
        )
        return _command_result(exit_code=1, stderr="boom")

    sandbox = ScriptedCustomToolSandbox(
        base_sandbox,
        tool_command_handler=tool_command_handler,
        cleanup_failure_calls=(2,),
    )
    prepared = replace(
        _build_prepared(),
        managed_custom_tools=(
            _build_managed_custom_tool(
                runtime="python",
                handler="tools/repo_search/handler.py:main",
            ),
        ),
    )
    executor = SandboxToolExecutor(
        session_sandbox_manager=FakeSessionSandboxManager(sandbox),
        runtime_environment_resolver=FakeRuntimeEnvironmentResolver(calls=[]),
    )
    output_path = _custom_tool_output_path(
        sandbox,
        "tool_custom_python_failure_cleanup_failure",
    )

    try:
        result = await executor.execute_tool_call(
            prepared=prepared,
            request=RuntimeToolCallRequest(
                tool_call_id="tool_custom_python_failure_cleanup_failure",
                tool_name="repo_search",
                raw_arguments={"query": "needle"},
                args={"query": "needle"},
            ),
        )
        output_exists = await sandbox.path_exists(output_path)
    finally:
        await sandbox.close()

    assert result.is_error is True
    assert output_exists is True
    assert result.result == {
        "content": [{"type": "text", "text": "boom"}],
        "details": {"error": "boom"},
    }


def test_custom_tool_process_error_strips_typescript_shell_noise() -> None:
    custom_tool = RuntimeManagedCustomTool(
        name="repo_search",
        description="Search the repository for matching content.",
        input_schema_json={"type": "object"},
        runtime="typescript",
        handler="tools/repo_search/handler.ts:main",
    )

    exc = _custom_tool_process_error(
        custom_tool=custom_tool,
        result=SimpleNamespace(
            exit_code=1,
            stdout="",
            stderr=(
                "sh: 36: source: not found\n"
                "Error: TS_FAIL_SENTINEL\n"
                "    at main (file:///workspace/.dari/agent-resources/custom-tool-runners/typescript_runner.mjs:1:1)"
            ),
            error=None,
        ),
    )

    assert str(exc) == (
        "Error: TS_FAIL_SENTINEL\n"
        "    at main (file:///workspace/.dari/agent-resources/custom-tool-runners/typescript_runner.mjs:1:1)"
    )


@pytest.mark.asyncio
async def test_acquire_session_sandbox_uses_tool_context_path_when_no_prepared() -> (
    None
):
    class ToolOnlyManager:
        def __init__(self) -> None:
            self.calls: list[tuple[RuntimeToolExecutionContext, dict[str, str]]] = []

        async def acquire_for_tool_execution(
            self,
            tool_context: RuntimeToolExecutionContext,
            *,
            runtime_environment: dict[str, str],
        ) -> SessionSandboxAcquireResult:
            self.calls.append((tool_context, runtime_environment))
            return SessionSandboxAcquireResult(
                session_sandbox_id="ssbx_tool",
                sandbox=SimpleNamespace(workspace_root="/workspace"),
                provisioned=False,
            )

    manager = ToolOnlyManager()
    executor = SandboxToolExecutor(
        session_sandbox_manager=manager,
        runtime_environment_resolver=FakeRuntimeEnvironmentResolver(calls=[]),
    )
    tool_context = RuntimeToolExecutionContext(
        session_id="sess_tool",
        message_id="msg_tool",
        attempt=2,
        version_id="ver_tool",
        session_sandbox_id="ssbx_tool",
    )

    result = await executor.acquire_session_sandbox(tool_context=tool_context)

    assert result.session_sandbox_id == "ssbx_tool"
    assert manager.calls == [(tool_context, {"TEST_ENV": "1"})]


@pytest.mark.asyncio
async def test_acquire_session_sandbox_rejects_manager_without_tool_support() -> None:
    executor = SandboxToolExecutor(
        session_sandbox_manager=object(),
        runtime_environment_resolver=FakeRuntimeEnvironmentResolver(calls=[]),
    )

    with pytest.raises(RuntimeError, match="does not support tool execution"):
        await executor.acquire_session_sandbox(
            tool_context=RuntimeToolExecutionContext(
                session_id="sess_tool",
                message_id="msg_tool",
                attempt=1,
                version_id="ver_tool",
                session_sandbox_id=None,
            )
        )


@pytest.mark.asyncio
async def test_run_tool_rejects_non_object_args_and_unknown_tool() -> None:
    executor = SandboxToolExecutor(
        session_sandbox_manager=object(),
        runtime_environment_resolver=FakeRuntimeEnvironmentResolver(calls=[]),
    )
    sandbox = SimpleNamespace(workspace_root="/workspace")

    with pytest.raises(RuntimeError, match="arguments must be an object"):
        await executor._run_tool(
            sandbox=sandbox,
            request=RuntimeToolCallRequest(
                tool_call_id="tool_bad_args",
                tool_name="read",
                raw_arguments=[],
                args=[],
            ),
            runtime_environment={},
            prepared=None,
        )

    with pytest.raises(RuntimeError, match="Unsupported managed runtime tool"):
        await executor._run_tool(
            sandbox=sandbox,
            request=RuntimeToolCallRequest(
                tool_call_id="tool_unknown",
                tool_name="unknown",
                raw_arguments={},
                args={},
            ),
            runtime_environment={},
            prepared=None,
        )


@pytest.mark.asyncio
async def test_shell_wrapped_tools_cover_defaults_successes_and_failures() -> None:
    class RecordingSandbox:
        workspace_root = "/workspace"

        def __init__(self, results: list[SimpleNamespace]) -> None:
            self.results = results
            self.commands: list[tuple[str, ...]] = []

        async def run_command(
            self,
            *,
            command: tuple[str, ...],
            envs: dict[str, str],
            timeout_seconds: float,
            stdin_text: str | None = None,
        ) -> SimpleNamespace:
            del envs, timeout_seconds, stdin_text
            self.commands.append(command)
            return self.results.pop(0)

    executor = SandboxToolExecutor(
        session_sandbox_manager=object(),
        runtime_environment_resolver=FakeRuntimeEnvironmentResolver(calls=[]),
    )
    sandbox = RecordingSandbox(
        [
            _command_result(exit_code=1, stdout=""),
            _command_result(exit_code=2, stderr="grep failed"),
            _command_result(exit_code=0, stdout="found.txt\n"),
            _command_result(exit_code=1, error="find failed"),
            _command_result(exit_code=0, stdout=""),
            _command_result(exit_code=1, stderr="ls failed"),
        ]
    )

    grep_empty = await executor._run_grep_tool(
        sandbox=sandbox,
        args={"pattern": "needle"},
        runtime_environment={},
    )
    with pytest.raises(RuntimeError, match="grep failed"):
        await executor._run_grep_tool(
            sandbox=sandbox,
            args={"pattern": "needle"},
            runtime_environment={},
        )
    find_result = await executor._run_find_tool(
        sandbox=sandbox,
        args={"pattern": "*.py", "path": "src"},
        runtime_environment={},
    )
    with pytest.raises(RuntimeError, match="find failed"):
        await executor._run_find_tool(
            sandbox=sandbox,
            args={"pattern": "*.py"},
            runtime_environment={},
        )
    ls_empty = await executor._run_ls_tool(
        sandbox=sandbox,
        args={},
        runtime_environment={},
    )
    with pytest.raises(RuntimeError, match="ls failed"):
        await executor._run_ls_tool(
            sandbox=sandbox,
            args={"path": "missing"},
            runtime_environment={},
        )

    assert grep_empty["content"][0]["text"] == "(no matches)"
    assert find_result["content"][0]["text"] == "found.txt"
    assert ls_empty["content"][0]["text"] == "(empty)"
    assert sandbox.commands[0][0:2] == ("bash", "-lc")
    assert sandbox.commands[2] == ("find", "src", "-name", "*.py")
    assert sandbox.commands[4] == ("ls", "-la", ".")


@pytest.mark.asyncio
async def test_bash_success_records_large_stderr_path() -> None:
    class LargeStderrSandbox:
        workspace_root = "/workspace"

        def __init__(self) -> None:
            self.files: dict[str, str] = {}

        async def run_command(
            self,
            *,
            command: tuple[str, ...],
            envs: dict[str, str],
            timeout_seconds: float,
            stdin_text: str | None = None,
        ) -> SimpleNamespace:
            del command, envs, timeout_seconds, stdin_text
            return _command_result(
                exit_code=0,
                stdout="",
                stderr="e" * (sandbox_tool_executor_module._MAX_TOOL_TEXT_BYTES + 10),
            )

        async def write_file(self, path: str, data: bytes | str) -> None:
            self.files[path] = data.decode("utf-8") if isinstance(data, bytes) else data

    executor = SandboxToolExecutor(
        session_sandbox_manager=object(),
        runtime_environment_resolver=FakeRuntimeEnvironmentResolver(calls=[]),
    )
    sandbox = LargeStderrSandbox()

    result = await executor._run_bash_tool(
        sandbox=sandbox,
        request=RuntimeToolCallRequest(
            tool_call_id="tool/id with spaces",
            tool_name="bash",
            raw_arguments={"command": "warn"},
            args={"command": "warn"},
        ),
        args={"command": "warn"},
        runtime_environment={},
    )

    details = result["details"]
    assert details["stderrTruncated"] is True
    assert details["stderrPath"] == (
        ".dari/agent-resources/tool-outputs/tool_id_with_spaces-stderr.txt"
    )
    assert next(iter(sandbox.files)).endswith("tool_id_with_spaces-stderr.txt")


def test_tool_sandbox_helper_error_branches() -> None:
    module = sandbox_tool_executor_module

    assert module._truncate_tool_text("abc", preserve_suffix="!") == "abc!"
    assert module._truncate_tool_text("abc", preserve_suffix="x" * 60000).startswith(
        "x"
    )
    assert module._tool_text_was_truncated("x" * 10) is False
    assert module._saved_output_message({}) == ""
    assert module._saved_output_message(
        {"stdout": "stdout.txt", "stderr": "stderr.txt"}
    ) == (
        "Full output saved in the workspace (read it if needed): "
        "stdout: stdout.txt, stderr: stderr.txt"
    )
    assert module._truncate_tool_detail({"a": ["x"]}) == {"a": ["x"]}
    assert module._parse_custom_tool_handler("tools/run.py:main") == (
        "tools/run.py",
        "main",
    )
    with pytest.raises(RuntimeError, match="must be formatted"):
        module._parse_custom_tool_handler("tools/run.py")
    assert (
        module._resolve_bundle_path(
            bundle_root="/workspace/bundle",
            candidate="tools/run.py",
        )
        == "/workspace/bundle/tools/run.py"
    )
    with pytest.raises(RuntimeError, match="must be relative"):
        module._resolve_bundle_path(
            bundle_root="/workspace/bundle",
            candidate="/abs.py",
        )
    with pytest.raises(RuntimeError, match="must stay within"):
        module._resolve_bundle_path(
            bundle_root="/workspace/bundle",
            candidate="tools/../run.py",
        )
    assert module._require_path_arg({"path": "a.txt"}) == "a.txt"
    assert module._require_path_arg({"filePath": "b.txt"}) == "b.txt"
    for payload in ({"path": ""}, {"path": 3}, {}):
        with pytest.raises(RuntimeError, match="path"):
            module._require_path_arg(payload)
    assert module._coerce_edit_replacements({"oldText": "a", "newText": "b"}) == [
        ("a", "b")
    ]
    for payload in ({"edits": []}, {"edits": "bad"}, {"edits": ["bad"]}):
        with pytest.raises(RuntimeError):
            module._coerce_edit_replacements(payload)
    with pytest.raises(RuntimeError, match="Did not find"):
        module._apply_exact_text_edits("abc", [("z", "x")], file_path="f.txt")
    with pytest.raises(RuntimeError, match="exactly one"):
        module._apply_exact_text_edits("abc abc", [("abc", "x")], file_path="f.txt")
    with pytest.raises(RuntimeError, match="must not overlap"):
        module._apply_exact_text_edits(
            "abcdef",
            [("abc", "x"), ("bcd", "y")],
            file_path="f.txt",
        )
    assert module._coerce_timeout(None, default=30) == 30
    assert module._coerce_timeout(100, default=30) == 30
    with pytest.raises(RuntimeError, match="positive number"):
        module._coerce_timeout(0, default=30)


def test_tool_context_and_custom_tool_resolution_branches() -> None:
    module = sandbox_tool_executor_module
    prepared = replace(
        _build_prepared(),
        managed_custom_tools=(
            _build_managed_custom_tool(
                runtime="python",
                handler="tools/repo_search/handler.py:main",
            ),
        ),
    )
    tool_context = RuntimeToolExecutionContext(
        session_id="sess_tool",
        message_id="msg_tool",
        attempt=1,
        version_id="ver_tool",
        session_sandbox_id=None,
    )

    assert module._resolve_tool_context(tool_context=tool_context, prepared=None) == (
        tool_context,
        None,
    )
    resolved_context, resolved_prepared = module._resolve_tool_context(
        tool_context=None,
        prepared=prepared,
    )
    assert resolved_context.session_id == prepared.session_id
    assert resolved_prepared is prepared
    with pytest.raises(RuntimeError, match="either tool_context or prepared"):
        module._resolve_tool_context(tool_context=tool_context, prepared=prepared)
    with pytest.raises(RuntimeError, match="requires tool_context or prepared"):
        module._resolve_tool_context(tool_context=None, prepared=None)
    assert (
        module._resolve_main_custom_tool(prepared=None, tool_name="repo_search") is None
    )
    assert (
        module._resolve_main_custom_tool(prepared=prepared, tool_name="missing") is None
    )
    assert (
        module._resolve_main_custom_tool(
            prepared=prepared, tool_name="repo_search"
        ).name
        == "repo_search"
    )


def test_custom_tool_error_classification_branches() -> None:
    module = sandbox_tool_executor_module
    python_tool = _build_managed_custom_tool(
        runtime="python",
        handler="tools/repo_search/handler.py:main",
    )
    typescript_tool = _build_managed_custom_tool(
        runtime="typescript",
        handler="tools/repo_search/handler.ts:main",
    )

    config_exc = module._custom_tool_process_error(
        custom_tool=python_tool,
        result=_command_result(
            exit_code=1,
            stderr="prefix DARI_CUSTOM_TOOL_CONFIG_ERROR: missing setting\nlater",
        ),
    )
    python_missing_exc = module._custom_tool_process_error(
        custom_tool=python_tool,
        result=_command_result(exit_code=127, error="No such file or directory"),
    )
    node_flag_exc = module._custom_tool_process_error(
        custom_tool=typescript_tool,
        result=_command_result(exit_code=1, stderr="node: bad option --strip"),
    )
    fallback_exc = module._custom_tool_process_error(
        custom_tool=python_tool,
        result=_command_result(exit_code=1, error="process failed"),
    )

    assert str(config_exc) == "DARI_CUSTOM_TOOL_CONFIG_ERROR: missing setting"
    assert "requires python3" in str(python_missing_exc)
    assert "Node runtime" in str(node_flag_exc)
    assert str(fallback_exc) == "process failed"
    assert (
        module._is_retryable_custom_tool_error(
            config_exc, result=_command_result(exit_code=1)
        )
        is False
    )
    assert (
        module._is_retryable_custom_tool_error(
            python_missing_exc, result=_command_result(exit_code=1)
        )
        is False
    )
    assert (
        module._is_retryable_custom_tool_error(
            node_flag_exc,
            result=_command_result(exit_code=1),
        )
        is True
    )
    assert (
        module._is_retryable_custom_tool_error(
            RuntimeError("requires a Node runtime that supports --flag"),
            result=_command_result(exit_code=1),
        )
        is False
    )
    assert (
        module._is_retryable_custom_tool_error(
            RuntimeError("output envelope"),
            result=_command_result(exit_code=0),
        )
        is True
    )
    assert (
        module._is_retryable_custom_tool_error(
            RuntimeError("other"),
            result=_command_result(exit_code=0),
        )
        is False
    )


@pytest.mark.asyncio
async def test_prepare_custom_tool_runner_rejects_unsupported_runtime() -> None:
    class RunnerSandbox:
        workspace_root = "/workspace"

        async def write_file(self, path: str, data: bytes | str) -> None:
            del path, data

    executor = SandboxToolExecutor(
        session_sandbox_manager=object(),
        runtime_environment_resolver=FakeRuntimeEnvironmentResolver(calls=[]),
    )

    with pytest.raises(RuntimeError, match="not supported"):
        await executor._prepare_custom_tool_runner(
            sandbox=RunnerSandbox(),
            custom_tool=_build_managed_custom_tool(
                runtime="ruby",
                handler="tools/repo_search/handler.rb:main",
            ),
            request=RuntimeToolCallRequest(
                tool_call_id="tool_ruby",
                tool_name="repo_search",
                raw_arguments={},
                args={},
            ),
        )


@pytest.mark.asyncio
async def test_sandbox_tool_executor_surfaces_clean_typescript_failure_text() -> None:
    class FailingSandbox:
        workspace_root = "/workspace"

        def __init__(self) -> None:
            self.commands: list[tuple[tuple[str, ...], str | None]] = []

        async def write_file(self, path: str, content: str) -> None:
            del path, content

        async def run_command(
            self,
            *,
            command: tuple[str, ...],
            envs: dict[str, str],
            timeout_seconds: float,
            stdin_text: str | None = None,
        ) -> SimpleNamespace:
            del envs, timeout_seconds
            self.commands.append((command, stdin_text))
            if command[:2] == ("sh", "-c"):
                return SimpleNamespace(exit_code=0, stdout="", stderr="", error=None)
            return SimpleNamespace(
                exit_code=1,
                stdout="",
                stderr=(
                    "sh: 36: source: not found\n"
                    "Error: TS_FAIL_SENTINEL\n"
                    "    at main (file:///workspace/tools/repo_search/handler.ts:3:9)"
                ),
                error=None,
            )

    sandbox = FailingSandbox()
    prepared = replace(
        _build_prepared(),
        managed_custom_tools=(
            _build_managed_custom_tool(
                runtime="typescript",
                handler="tools/repo_search/handler.ts:main",
            ),
        ),
    )
    executor = SandboxToolExecutor(
        session_sandbox_manager=FakeSessionSandboxManager(sandbox),
        runtime_environment_resolver=FakeRuntimeEnvironmentResolver(calls=[]),
    )

    result = await executor.execute_tool_call(
        prepared=prepared,
        request=RuntimeToolCallRequest(
            tool_call_id="tool_custom_typescript_failure",
            tool_name="repo_search",
            raw_arguments={"query": "needle"},
            args={"query": "needle"},
        ),
    )

    assert result.is_error is True
    assert result.result == {
        "content": [
            {
                "type": "text",
                "text": (
                    "Error: TS_FAIL_SENTINEL\n"
                    "    at main (file:///workspace/tools/repo_search/handler.ts:3:9)"
                ),
            }
        ],
        "details": {
            "error": (
                "Error: TS_FAIL_SENTINEL\n"
                "    at main (file:///workspace/tools/repo_search/handler.ts:3:9)"
            )
        },
    }
