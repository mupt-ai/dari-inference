from __future__ import annotations

import io
import zipfile

import pytest

from agent_host.execution import (
    LocalRuntimeSandboxProvider,
    build_workspace_zip_archive,
)
from agent_host.execution.workspace_archive import (
    WorkspaceArchiveError,
    WorkspaceArchivePathError,
    _format_command_failure,
)


@pytest.mark.asyncio
async def test_build_workspace_zip_archive_includes_full_workspace() -> None:
    provider = LocalRuntimeSandboxProvider()
    sandbox = await provider.create_sandbox(
        session_id="sess_123",
        message_id="msg_123",
        attempt=1,
        envs={},
        metadata={},
        timeout_seconds=30,
    )
    try:
        await sandbox.make_dir(f"{sandbox.workspace_root}/reports")
        await sandbox.write_file(f"{sandbox.workspace_root}/reports/summary.txt", b"ok")
        await sandbox.write_file(f"{sandbox.workspace_root}/notes.txt", b"hello")

        archive = await build_workspace_zip_archive(
            sandbox,
            session_id="sess_123",
            paths=[],
            timeout_seconds=30,
        )
    finally:
        await sandbox.close()

    assert archive.filename == "workspace-sess_123.zip"
    with zipfile.ZipFile(io.BytesIO(archive.data)) as zip_file:
        assert zip_file.read("reports/summary.txt") == b"ok"
        assert zip_file.read("notes.txt") == b"hello"


@pytest.mark.asyncio
async def test_build_workspace_zip_archive_includes_selected_subdirectories() -> None:
    provider = LocalRuntimeSandboxProvider()
    sandbox = await provider.create_sandbox(
        session_id="sess_123",
        message_id="msg_123",
        attempt=1,
        envs={},
        metadata={},
        timeout_seconds=30,
    )
    try:
        await sandbox.make_dir(f"{sandbox.workspace_root}/reports")
        await sandbox.make_dir(f"{sandbox.workspace_root}/logs")
        await sandbox.write_file(f"{sandbox.workspace_root}/reports/summary.txt", b"ok")
        await sandbox.write_file(f"{sandbox.workspace_root}/logs/app.log", b"skip")

        archive = await build_workspace_zip_archive(
            sandbox,
            session_id="sess_123",
            paths=["reports"],
            timeout_seconds=30,
        )
    finally:
        await sandbox.close()

    with zipfile.ZipFile(io.BytesIO(archive.data)) as zip_file:
        assert zip_file.read("reports/summary.txt") == b"ok"
        assert "logs/app.log" not in zip_file.namelist()


@pytest.mark.asyncio
async def test_build_workspace_zip_archive_rejects_missing_directory() -> None:
    provider = LocalRuntimeSandboxProvider()
    sandbox = await provider.create_sandbox(
        session_id="sess_123",
        message_id="msg_123",
        attempt=1,
        envs={},
        metadata={},
        timeout_seconds=30,
    )
    try:
        with pytest.raises(WorkspaceArchivePathError, match="does not exist"):
            await build_workspace_zip_archive(
                sandbox,
                session_id="sess_123",
                paths=["missing"],
                timeout_seconds=30,
            )
    finally:
        await sandbox.close()


class _CommandResult:
    def __init__(
        self,
        *,
        exit_code: int = 0,
        stdout: str = "",
        stderr: str = "",
        error: str | None = None,
    ) -> None:
        self.exit_code = exit_code
        self.stdout = stdout
        self.stderr = stderr
        self.error = error


class _FakeSandbox:
    workspace_root = "/workspace"

    def __init__(self, result: _CommandResult, data: bytes = b"zip") -> None:
        self.result = result
        self.data = data
        self.commands: list[tuple[str, ...]] = []

    async def run_command(self, **kwargs):  # noqa: ANN003, ANN201
        self.commands.append(tuple(kwargs["command"]))
        return self.result

    async def read_file(self, path: str) -> bytes:
        return self.data


@pytest.mark.asyncio
async def test_build_workspace_zip_archive_reports_command_failures() -> None:
    sandbox = _FakeSandbox(
        _CommandResult(exit_code=1, stderr="permission denied"),
    )

    with pytest.raises(WorkspaceArchiveError, match="permission denied"):
        await build_workspace_zip_archive(
            sandbox,
            session_id="sess_123",
            paths=[],
            timeout_seconds=30,
        )


@pytest.mark.asyncio
async def test_build_workspace_zip_archive_rejects_invalid_command_response() -> None:
    sandbox = _FakeSandbox(_CommandResult(stdout="not json"))

    with pytest.raises(WorkspaceArchiveError, match="invalid response"):
        await build_workspace_zip_archive(
            sandbox,
            session_id="sess_123",
            paths=[],
            timeout_seconds=30,
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["invalid_path", "not_found", "not_directory"])
async def test_build_workspace_zip_archive_maps_path_statuses(status: str) -> None:
    sandbox = _FakeSandbox(_CommandResult(stdout=f'{{"status":"{status}"}}'))

    with pytest.raises(WorkspaceArchivePathError, match="Failed to create"):
        await build_workspace_zip_archive(
            sandbox,
            session_id="sess_123",
            paths=[],
            timeout_seconds=30,
        )


@pytest.mark.asyncio
async def test_build_workspace_zip_archive_maps_generic_error_status() -> None:
    sandbox = _FakeSandbox(
        _CommandResult(stdout='{"status":"error","message":"zip failed"}'),
    )

    with pytest.raises(WorkspaceArchiveError, match="zip failed"):
        await build_workspace_zip_archive(
            sandbox,
            session_id="sess_123",
            paths=[],
            timeout_seconds=30,
        )


@pytest.mark.asyncio
async def test_build_workspace_zip_archive_cleans_up_after_success() -> None:
    sandbox = _FakeSandbox(_CommandResult(stdout='{"status":"ok"}'), data=b"abc")

    archive = await build_workspace_zip_archive(
        sandbox,
        session_id="sess_123",
        paths=["logs"],
        timeout_seconds=60,
    )

    assert archive.size_bytes == 3
    assert archive.data == b"abc"
    assert sandbox.commands[-1] == ("rm", "-f", sandbox.commands[-1][-1])


def test_format_command_failure_prefers_stderr_then_error() -> None:
    assert _format_command_failure(" stderr text ", None).endswith("stderr text")
    assert _format_command_failure("", "timeout").endswith("timeout")
    assert _format_command_failure("", None) == "Failed to create workspace archive."
