from __future__ import annotations

import base64
from dataclasses import dataclass, replace
import io
from pathlib import Path
import shutil
import subprocess
from types import SimpleNamespace
import tarfile

import pytest

from agent_host.contracts import (
    AgentManifest,
    CustomTool,
    PiSandboxProvisioningRequest,
    PiToolExecutionContext,
    PiToolExecutionRequest,
    PreparedSessionExecution,
)
from agent_host.execution import (
    LocalRuntimeSandboxProvider,
    PiToolSandboxExecutor,
    SessionSandboxAcquireResult,
    build_custom_tool_bundle_root,
    build_projected_skills_archive,
    build_projected_skills_root,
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
        self.provisioning_calls: list[
            tuple[PiSandboxProvisioningRequest, dict[str, str]]
        ] = []
        self.tool_execution_calls: list[
            tuple[PiToolExecutionContext, dict[str, str]]
        ] = []

    async def acquire_for_provisioning_request(
        self,
        request: PiSandboxProvisioningRequest,
        *,
        runtime_environment: dict[str, str],
    ) -> SessionSandboxAcquireResult:
        self.provisioning_calls.append((request, runtime_environment))
        return SessionSandboxAcquireResult(
            session_sandbox_id="ssbx_123",
            sandbox=self._sandbox,
            provisioned=False,
        )

    async def acquire_for_tool_execution(
        self,
        tool_context: PiToolExecutionContext,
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
        manifest_json=None,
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


def _custom_tool_bundle_root(sandbox) -> str:
    return build_custom_tool_bundle_root(sandbox.workspace_root)


def _build_source_archive_with_skill() -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(
        fileobj=buffer, mode="w:gz", format=tarfile.PAX_FORMAT
    ) as archive:
        files = {
            "dari.yml": (
                "\n".join(
                    [
                        "name: support-agent",
                        "harness: pi",
                        "instructions:",
                        "  system: prompts/system.md",
                        "runtime:",
                        "  dockerfile: Dockerfile",
                        "skills:",
                        "  - name: review",
                        "    path: skills/review",
                    ]
                )
                + "\n"
            ).encode("utf-8"),
            "Dockerfile": b"FROM node:20-bookworm\n",
            "prompts/system.md": b"You are a managed runtime test bundle.\n",
            "skills/review/SKILL.md": (
                "\n".join(
                    [
                        "---",
                        "name: review",
                        "description: Review code changes.",
                        "---",
                        "",
                        "Review the current code changes.",
                    ]
                )
                + "\n"
            ).encode("utf-8"),
            "skills/review/checklist.md": b"- Inspect changed files\n",
        }
        for relative_path, payload in files.items():
            member = tarfile.TarInfo(relative_path)
            member.size = len(payload)
            member.mode = 0o644
            member.mtime = 0
            archive.addfile(member, io.BytesIO(payload))
    return buffer.getvalue()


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
            tool_context=prepared.as_tool_execution_context(),
            request=PiToolExecutionRequest(
                tool_call_id="tool_write",
                tool_name="write",
                raw_arguments={"filePath": "notes.txt", "content": "hello"},
                args={"filePath": "notes.txt", "content": "hello"},
            ),
        )
        read_result = await executor.execute_tool_call(
            tool_context=prepared.as_tool_execution_context(),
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
    expected_context = prepared.as_tool_execution_context()
    assert sandbox_manager.tool_execution_calls == [
        (expected_context, {"TEST_ENV": "1"}),
        (expected_context, {"TEST_ENV": "1"}),
    ]
    assert sandbox_manager.provisioning_calls == []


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
            tool_context=prepared.as_tool_execution_context(),
            request=PiToolExecutionRequest(
                tool_call_id="tool_write_path",
                tool_name="write",
                raw_arguments={"path": "notes.txt", "content": "hello"},
                args={"path": "notes.txt", "content": "hello"},
            ),
        )
        read_result = await executor.execute_tool_call(
            tool_context=prepared.as_tool_execution_context(),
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
async def test_pi_tool_sandbox_executor_provisions_from_provisioning_request() -> None:
    provider = LocalRuntimeSandboxProvider()
    sandbox = await provider.create_sandbox(
        session_id="sess_123",
        message_id="msg_123",
        attempt=1,
        envs={},
        metadata={},
        timeout_seconds=60,
    )
    request = PiSandboxProvisioningRequest(
        session_id="sess_123",
        message_id="msg_123",
        attempt=1,
        version_id="ver_123",
        message_parts=[{"type": "text", "text": "hello"}],
    )
    sandbox_manager = FakeSessionSandboxManager(sandbox)
    executor = PiToolSandboxExecutor(
        session_sandbox_manager=sandbox_manager,
        runtime_environment_resolver=FakeRuntimeEnvironmentResolver(calls=[]),
    )

    try:
        await executor.acquire_session_sandbox(request=request)
    finally:
        await sandbox.close()

    assert sandbox_manager.provisioning_calls == [(request, {"TEST_ENV": "1"})]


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
            tool_context=prepared.as_tool_execution_context(),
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
            tool_context=prepared.as_tool_execution_context(),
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
            tool_context=prepared.as_tool_execution_context(),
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
        tool_context=prepared.as_tool_execution_context(),
        request=PiToolExecutionRequest(
            tool_call_id="tool_bash_shell",
            tool_name="bash",
            raw_arguments={"command": "printf ok"},
            args={"command": "printf ok"},
        ),
    )
    grep_result = await executor.execute_tool_call(
        tool_context=prepared.as_tool_execution_context(),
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
async def test_pi_tool_sandbox_executor_rejects_bash_targeting_projected_root() -> None:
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
            del envs, timeout_seconds, stdin_text
            self.commands.append((command, {}, 0))
            return SimpleNamespace(
                exit_code=0,
                stdout="ok",
                stderr="",
                error=None,
            )

    sandbox = RecordingSandbox()
    projected_root = build_projected_skills_root("ver_999")
    prepared = replace(
        _build_prepared(),
        projected_skills_root=projected_root,
    )
    executor = PiToolSandboxExecutor(
        session_sandbox_manager=FakeSessionSandboxManager(sandbox),
        runtime_environment_resolver=FakeRuntimeEnvironmentResolver(calls=[]),
    )

    result = await executor.execute_tool_call(
        tool_context=prepared.as_tool_execution_context(),
        request=PiToolExecutionRequest(
            tool_call_id="tool_bash_projected_root",
            tool_name="bash",
            raw_arguments={"command": f"cat {projected_root}/skills/review/SKILL.md"},
            args={"command": f"cat {projected_root}/skills/review/SKILL.md"},
        ),
    )

    assert result.is_error is True
    assert result.result == {
        "content": [
            {
                "type": "text",
                "text": (
                    "Managed PI bash commands must not reference the projected "
                    "skill root."
                ),
            }
        ],
        "details": {
            "error": (
                "Managed PI bash commands must not reference the projected skill root."
            )
        },
    }
    assert sandbox.commands == []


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
            tool_context=prepared.as_tool_execution_context(),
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
async def test_pi_tool_sandbox_executor_reads_projected_skill_files_without_sandbox() -> (
    None
):
    projected_root = build_projected_skills_root("ver_123")
    shutil.rmtree(projected_root, ignore_errors=True)
    manifest_json = {
        "name": "support-agent",
        "harness": "pi",
        "instructions": {"system": "prompts/system.md"},
        "runtime": {"dockerfile": "Dockerfile"},
        "built_in_tools": [],
        "custom_tools": [],
        "sandbox": {
            "provider": "e2b",
            "provider_api_key_secret": "E2B_API_KEY",
        },
        "skills": [
            {
                "name": "review",
                "source_path": "skills/review",
                "skill_file": "skills/review/SKILL.md",
                "description": "Review code changes.",
            }
        ],
    }
    projected_archive = build_projected_skills_archive(
        source_archive_bytes=_build_source_archive_with_skill(),
        manifest=AgentManifest.from_mapping(manifest_json),
    )
    assert projected_archive is not None
    prepared = PreparedSessionExecution(
        session_id="sess_123",
        message_id="msg_123",
        attempt=1,
        version_id="ver_123",
        manifest_json=manifest_json,
        message_parts=[{"type": "text", "text": "hello"}],
        version_runtime_metadata_json={"agent_host": {"execution_backend": "sandbox"}},
        session_sandbox_id="ssbx_123",
        projected_skills_archive_base64=base64.b64encode(projected_archive).decode(
            "ascii"
        ),
        projected_skills_root=projected_root,
    )
    env_resolver = FakeRuntimeEnvironmentResolver(calls=[])
    sandbox_manager = FakeSessionSandboxManager(object())
    executor = PiToolSandboxExecutor(
        session_sandbox_manager=sandbox_manager,
        runtime_environment_resolver=env_resolver,
    )

    try:
        result = await executor.execute_tool_call(
            tool_context=prepared.as_tool_execution_context(),
            request=PiToolExecutionRequest(
                tool_call_id="tool_projected_read",
                tool_name="read",
                raw_arguments={
                    "filePath": f"{projected_root}/skills/review/SKILL.md",
                },
                args={"filePath": f"{projected_root}/skills/review/SKILL.md"},
            ),
        )
        assert result.is_error is False
        assert result.result["details"]["filePath"] == (
            f"{projected_root}/skills/review/SKILL.md"
        )
        assert result.result["details"]["sizeBytes"] > 0
        assert result.result["content"] == [
            {
                "type": "text",
                "text": "---\nname: review\ndescription: Review code changes.\n---\n\nReview the current code changes.\n",
            }
        ]
        assert Path(projected_root, "skills/review/checklist.md").is_file()
        assert env_resolver.calls == []
        assert sandbox_manager.provisioning_calls == []
        assert sandbox_manager.tool_execution_calls == []
    finally:
        shutil.rmtree(projected_root, ignore_errors=True)


@pytest.mark.asyncio
async def test_pi_tool_sandbox_executor_reads_projected_skill_files_with_pi_path_arg() -> (
    None
):
    projected_root = build_projected_skills_root("ver_124")
    shutil.rmtree(projected_root, ignore_errors=True)
    manifest_json = {
        "name": "support-agent",
        "harness": "pi",
        "instructions": {"system": "prompts/system.md"},
        "runtime": {"dockerfile": "Dockerfile"},
        "built_in_tools": [],
        "custom_tools": [],
        "sandbox": {
            "provider": "e2b",
            "provider_api_key_secret": "E2B_API_KEY",
        },
        "skills": [
            {
                "name": "review",
                "source_path": "skills/review",
                "skill_file": "skills/review/SKILL.md",
                "description": "Review code changes.",
            }
        ],
    }
    projected_archive = build_projected_skills_archive(
        source_archive_bytes=_build_source_archive_with_skill(),
        manifest=AgentManifest.from_mapping(manifest_json),
    )
    assert projected_archive is not None
    prepared = PreparedSessionExecution(
        session_id="sess_123",
        message_id="msg_123",
        attempt=1,
        version_id="ver_124",
        manifest_json=manifest_json,
        message_parts=[{"type": "text", "text": "hello"}],
        version_runtime_metadata_json={"agent_host": {"execution_backend": "sandbox"}},
        session_sandbox_id="ssbx_123",
        projected_skills_archive_base64=base64.b64encode(projected_archive).decode(
            "ascii"
        ),
        projected_skills_root=projected_root,
    )
    executor = PiToolSandboxExecutor(
        session_sandbox_manager=FakeSessionSandboxManager(object()),
        runtime_environment_resolver=FakeRuntimeEnvironmentResolver(calls=[]),
    )

    try:
        result = await executor.execute_tool_call(
            tool_context=prepared.as_tool_execution_context(),
            request=PiToolExecutionRequest(
                tool_call_id="tool_projected_read_path",
                tool_name="read",
                raw_arguments={"path": f"{projected_root}/skills/review/SKILL.md"},
                args={"path": f"{projected_root}/skills/review/SKILL.md"},
            ),
        )
    finally:
        shutil.rmtree(projected_root, ignore_errors=True)

    assert result.is_error is False
    assert result.result["details"]["filePath"] == (
        f"{projected_root}/skills/review/SKILL.md"
    )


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
    custom_tool_bundle_root = _custom_tool_bundle_root(sandbox)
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
            tool_context=prepared.as_tool_execution_context(),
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
    custom_tool_bundle_root = _custom_tool_bundle_root(sandbox)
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
            tool_context=prepared.as_tool_execution_context(),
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
    custom_tool_bundle_root = _custom_tool_bundle_root(sandbox)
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
            tool_context=prepared.as_tool_execution_context(),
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
            del command, envs, timeout_seconds, stdin_text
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

        async def read_file(self, path: str) -> bytes:
            del path
            raise FileNotFoundError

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
        tool_context=prepared.as_tool_execution_context(),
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
