from __future__ import annotations

import io
import zipfile

import pytest

from agent_host.execution import LocalRuntimeSandboxProvider, build_workspace_zip_archive
from agent_host.execution.workspace_archive import WorkspaceArchivePathError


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
