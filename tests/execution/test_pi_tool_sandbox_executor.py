from __future__ import annotations

from dataclasses import dataclass, replace
import shutil
import subprocess
from types import SimpleNamespace

import pytest

from agent_host.contracts import (
    CustomTool,
    PiToolExecutionRequest,
    PreparedSessionExecution,
)
from agent_host.execution import (
    LocalRuntimeSandboxProvider,
    PiToolSandboxExecutor,
    SessionSandboxAcquireResult,
    build_managed_source_bundle_root,
)
from agent_host.execution.pi.tool_sandbox_executor import _custom_tool_process_error


@dataclass(slots=True)
class FakeRuntimeEnvironmentResolver:
    calls: list[str]

    async def build_for_session(self, session_id: str) -> dict[str, str]:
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
        manifest_json={"harness": "pi", "sdk": "pi"},
        message_parts=[{"type": "text", "text": "hello"}],
        version_runtime_metadata_json={"agent_host": {"execution_backend": "sandbox"}},
        session_sandbox_id="ssbx_123",
    )


def _build_custom_tool_manifest(*, runtime: str, handler: str) -> dict[str, object]:
    return {
        "name": "support-agent",
        "harness": "pi",
        "instructions": {"system": "prompts/system.md"},
        "runtime": {"dockerfile": "Dockerfile"},
        "built_in_tools": [],
        "sandbox": {
            "provider": "e2b",
            "provider_api_key_secret": "E2B_API_KEY",
        },
        "custom_tools": [
            {
                "name": "repo_search",
                "source_name": "repo_search",
                "source_path": "tools/repo_search",
                "description": "Search the repository for matching content.",
                "input_schema": "tools/repo_search/input.schema.json",
                "runtime": runtime,
                "handler": handler,
                "execution_mode": "main",
            }
        ],
    }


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
    assert sandbox_manager.calls == [
        (prepared, {"TEST_ENV": "1"}),
        (prepared, {"TEST_ENV": "1"}),
    ]


@pytest.mark.asyncio
async def test_pi_tool_sandbox_executor_accepts_pi_path_args_for_read_and_write() -> (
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
    executor = PiToolSandboxExecutor(
        session_sandbox_manager=FakeSessionSandboxManager(sandbox),
        runtime_environment_resolver=FakeRuntimeEnvironmentResolver(calls=[]),
    )

    try:
        write_result = await executor.execute_tool_call(
            prepared=prepared,
            request=PiToolExecutionRequest(
                tool_call_id="tool_write_path",
                tool_name="write",
                raw_arguments={"path": "notes.txt", "content": "hello"},
                args={"path": "notes.txt", "content": "hello"},
            ),
        )
        read_result = await executor.execute_tool_call(
            prepared=prepared,
            request=PiToolExecutionRequest(
                tool_call_id="tool_read_path",
                tool_name="read",
                raw_arguments={"path": "notes.txt"},
                args={"path": "notes.txt"},
            ),
        )
    finally:
        await sandbox.close()

    assert write_result.is_error is False
    assert read_result.is_error is False
    assert write_result.result["details"] == {
        "filePath": "notes.txt",
        "bytesWritten": 5,
    }
    assert read_result.result["details"] == {
        "filePath": "notes.txt",
        "sizeBytes": 5,
    }


@pytest.mark.asyncio
async def test_pi_tool_sandbox_executor_prefers_prepared_acquisition_when_available() -> (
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
    executor = PiToolSandboxExecutor(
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
            "command": "printf '%s\\n' \"$TEST_ENV\" && cat script.txt",
            "exitCode": 0,
            "stdout": "1\ngamma beta",
            "stderr": "",
        },
    }


@pytest.mark.asyncio
async def test_pi_tool_sandbox_executor_accepts_pi_edit_shape() -> None:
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
async def test_pi_tool_sandbox_executor_uses_bash_for_shell_wrapped_tools() -> None:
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
    executor = PiToolSandboxExecutor(
        session_sandbox_manager=FakeSessionSandboxManager(sandbox),
        runtime_environment_resolver=FakeRuntimeEnvironmentResolver(calls=[]),
    )

    bash_result = await executor.execute_tool_call(
        prepared=prepared,
        request=PiToolExecutionRequest(
            tool_call_id="tool_bash_shell",
            tool_name="bash",
            raw_arguments={"command": "printf ok"},
            args={"command": "printf ok"},
        ),
    )
    grep_result = await executor.execute_tool_call(
        prepared=prepared,
        request=PiToolExecutionRequest(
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
        "command -v rg >/dev/null 2>&1 && rg -n -- needle /workspace/src || grep -R -n -- needle /workspace/src",
    )
    assert sandbox.commands[0][1] == {"TEST_ENV": "1"}
    assert sandbox.commands[1][1] == {"TEST_ENV": "1"}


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


@pytest.mark.asyncio
async def test_pi_tool_sandbox_executor_rejects_source_bundle_mutation() -> None:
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
                tool_call_id="tool_source_bundle_write",
                tool_name="write",
                raw_arguments={
                    "filePath": ".dari/agent-resources/source-bundle/skills/review/SKILL.md",
                    "content": "mutate",
                },
                args={
                    "filePath": ".dari/agent-resources/source-bundle/skills/review/SKILL.md",
                    "content": "mutate",
                },
            ),
        )
    finally:
        await sandbox.close()

    assert result.is_error is True
    assert result.result == {
        "content": [
            {
                "type": "text",
                "text": (
                    "Managed PI write/edit tools must not modify "
                    ".dari/agent-resources/source-bundle."
                ),
            }
        ],
        "details": {
            "error": (
                "Managed PI write/edit tools must not modify "
                ".dari/agent-resources/source-bundle."
            ),
        },
    }


@pytest.mark.asyncio
async def test_pi_tool_sandbox_executor_runs_python_custom_tools_in_sandbox() -> None:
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
        manifest_json=_build_custom_tool_manifest(
            runtime="python",
            handler="tools/repo_search/handler.py:main",
        ),
    )
    executor = PiToolSandboxExecutor(
        session_sandbox_manager=FakeSessionSandboxManager(sandbox),
        runtime_environment_resolver=FakeRuntimeEnvironmentResolver(calls=[]),
    )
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
            request=PiToolExecutionRequest(
                tool_call_id="tool_custom_python",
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
                "text": '{"env": true, "matches": ["needle"]}',
            }
        ],
        "details": {
            "output": {"matches": ["needle"], "env": True},
        },
    }


@pytest.mark.asyncio
async def test_pi_tool_sandbox_executor_runs_python_custom_tools_with_relative_imports() -> (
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
        manifest_json=_build_custom_tool_manifest(
            runtime="python",
            handler="tools/repo_search/handler.py:main",
        ),
    )
    executor = PiToolSandboxExecutor(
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
            request=PiToolExecutionRequest(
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
async def test_pi_tool_sandbox_executor_runs_typescript_custom_tools_in_sandbox() -> (
    None
):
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
        manifest_json=_build_custom_tool_manifest(
            runtime="typescript",
            handler="tools/repo_search/handler.ts:main",
        ),
    )
    executor = PiToolSandboxExecutor(
        session_sandbox_manager=FakeSessionSandboxManager(sandbox),
        runtime_environment_resolver=FakeRuntimeEnvironmentResolver(calls=[]),
    )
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
            request=PiToolExecutionRequest(
                tool_call_id="tool_custom_typescript",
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
                "text": '{"matches": ["needle"], "runtime": "typescript"}',
            }
        ],
        "details": {
            "output": {"matches": ["needle"], "runtime": "typescript"},
        },
    }


def test_custom_tool_process_error_strips_typescript_shell_noise() -> None:
    custom_tool = CustomTool(
        name="repo_search",
        source_name="repo_search",
        source_path="tools/repo_search",
        description="Search the repository for matching content.",
        input_schema="tools/repo_search/input.schema.json",
        runtime="typescript",
        handler="tools/repo_search/handler.ts:main",
        execution_mode="main",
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
async def test_pi_tool_sandbox_executor_surfaces_clean_typescript_failure_text() -> (
    None
):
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
        manifest_json=_build_custom_tool_manifest(
            runtime="typescript",
            handler="tools/repo_search/handler.ts:main",
        ),
    )
    executor = PiToolSandboxExecutor(
        session_sandbox_manager=FakeSessionSandboxManager(sandbox),
        runtime_environment_resolver=FakeRuntimeEnvironmentResolver(calls=[]),
    )

    result = await executor.execute_tool_call(
        prepared=prepared,
        request=PiToolExecutionRequest(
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
