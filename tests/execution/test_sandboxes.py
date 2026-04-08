from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest
from e2b.sandbox.commands.command_handle import CommandExitException

from agent_host.execution import (
    InMemoryObjectStore,
    E2BRuntimeSandboxProvider,
    LocalRuntimeSandboxProvider,
    ObjectStoreSessionWorkspaceStore,
)
from agent_host.execution.sandboxes import E2BRuntimeSandbox


@pytest.mark.asyncio
async def test_local_runtime_sandbox_round_trips_files_and_lists_entries() -> None:
    provider = LocalRuntimeSandboxProvider()
    sandbox = await provider.create_sandbox(
        session_id="sess_123",
        message_id="msg_123",
        attempt=1,
        envs={},
        metadata={},
        timeout_seconds=60,
    )
    try:
        await sandbox.write_file("notes/a.txt", b"hello")
        await sandbox.write_file("reply.md", b"done")

        assert await sandbox.read_file("notes/a.txt") == b"hello"
        root_entries = await sandbox.list_directory()
        assert [(entry.path, entry.entry_type) for entry in root_entries] == [
            ("notes", "directory"),
            ("reply.md", "file"),
        ]
        tree_entries = await sandbox.list_tree()
        assert [(entry.path, entry.entry_type) for entry in tree_entries] == [
            ("notes", "directory"),
            ("notes/a.txt", "file"),
            ("reply.md", "file"),
        ]
    finally:
        await sandbox.close()


@pytest.mark.asyncio
async def test_local_runtime_sandbox_rejects_workspace_traversal() -> None:
    provider = LocalRuntimeSandboxProvider()
    sandbox = await provider.create_sandbox(
        session_id="sess_123",
        message_id="msg_123",
        attempt=1,
        envs={},
        metadata={},
        timeout_seconds=60,
    )
    try:
        with pytest.raises(ValueError):
            await sandbox.write_file("../escape.txt", b"nope")
    finally:
        await sandbox.close()


@pytest.mark.asyncio
async def test_local_runtime_sandbox_runs_commands_inside_workspace() -> None:
    provider = LocalRuntimeSandboxProvider()
    sandbox = await provider.create_sandbox(
        session_id="sess_123",
        message_id="msg_123",
        attempt=1,
        envs={"TEST_VALUE": "ok"},
        metadata={},
        timeout_seconds=60,
    )
    try:
        result = await sandbox.run_command(
            command=(
                sys.executable,
                "-c",
                "from pathlib import Path; Path('cmd.txt').write_text('ok', encoding='utf-8'); print('done')",
            ),
            envs={"TEST_VALUE": "ok"},
            timeout_seconds=5.0,
        )

        assert result.exit_code == 0
        assert result.stdout.strip() == "done"
        assert await sandbox.read_file("cmd.txt") == b"ok"
    finally:
        await sandbox.close()


@pytest.mark.asyncio
async def test_local_runtime_sandbox_returns_timeout_result() -> None:
    provider = LocalRuntimeSandboxProvider()
    sandbox = await provider.create_sandbox(
        session_id="sess_123",
        message_id="msg_123",
        attempt=1,
        envs={},
        metadata={},
        timeout_seconds=60,
    )
    try:
        result = await sandbox.run_command(
            command=(sys.executable, "-c", "import time; time.sleep(0.2)"),
            envs={},
            timeout_seconds=0.01,
        )

        assert result.exit_code == 124
        assert "timed out" in (result.error or "").lower()
    finally:
        await sandbox.close()


@pytest.mark.asyncio
async def test_e2b_runtime_sandbox_list_tree_recurses_into_nested_directories() -> None:
    class FakeFiles:
        def __init__(self) -> None:
            self.calls: list[tuple[str, int | None]] = []

        def list(self, path: str, depth: int | None):
            self.calls.append((path, depth))
            entries = {
                "/workspace": [
                    SimpleNamespace(
                        path="/workspace/notes",
                        name="notes",
                        type=SimpleNamespace(value="dir"),
                        size=0,
                    ),
                    SimpleNamespace(
                        path="/workspace/reply.md",
                        name="reply.md",
                        type=SimpleNamespace(value="file"),
                        size=5,
                    ),
                ],
                "/workspace/notes": [
                    SimpleNamespace(
                        path="/workspace/notes/a.txt",
                        name="a.txt",
                        type=SimpleNamespace(value="file"),
                        size=15,
                    )
                ],
            }
            return entries[path]

    fake_sandbox = SimpleNamespace(
        sandbox_id="sbx_123",
        files=FakeFiles(),
    )
    sandbox = E2BRuntimeSandbox(fake_sandbox)

    tree_entries = await sandbox.list_tree()

    assert [(entry.path, entry.entry_type) for entry in tree_entries] == [
        ("notes", "directory"),
        ("notes/a.txt", "file"),
        ("reply.md", "file"),
    ]
    assert fake_sandbox.files.calls == [
        ("/workspace", 1),
        ("/workspace/notes", 1),
    ]


@pytest.mark.asyncio
async def test_e2b_runtime_sandbox_normalizes_non_zero_command_exits() -> None:
    class FakeCommands:
        def run(self, *args, **kwargs):  # noqa: ANN002, ANN003
            raise CommandExitException(
                stderr="boom",
                stdout="partial output",
                exit_code=7,
                error="command failed",
            )

    fake_sandbox = SimpleNamespace(
        sandbox_id="sbx_456",
        commands=FakeCommands(),
    )
    sandbox = E2BRuntimeSandbox(fake_sandbox)

    result = await sandbox.run_command(
        command=("python", "-c", "raise SystemExit(7)"),
        envs={"TEST": "1"},
        timeout_seconds=5.0,
    )

    assert result.exit_code == 7
    assert result.stdout == "partial output"
    assert result.stderr == "boom"
    assert result.error == "command failed"


@pytest.mark.asyncio
async def test_e2b_runtime_sandbox_provider_ensures_workspace_root_exists(
    monkeypatch,
) -> None:
    class FakeFiles:
        def __init__(self) -> None:
            self.make_dir_calls: list[str] = []

        def make_dir(self, path: str) -> bool:
            self.make_dir_calls.append(path)
            return True

    created = SimpleNamespace(sandbox_id="sbx_created", files=FakeFiles())
    connected = SimpleNamespace(sandbox_id="sbx_connected", files=FakeFiles())

    class FakeSandbox:
        @classmethod
        def create(cls, *args, **kwargs):  # noqa: ANN002, ANN003
            return created

        @classmethod
        def connect(cls, *args, **kwargs):  # noqa: ANN002, ANN003
            return connected

    monkeypatch.setitem(sys.modules, "e2b", SimpleNamespace(Sandbox=FakeSandbox))

    provider = E2BRuntimeSandboxProvider(timeout_seconds=300)
    created_runtime = await provider.create_sandbox(
        session_id="sess_123",
        message_id="msg_123",
        attempt=1,
        envs={},
        metadata={},
        timeout_seconds=300,
    )
    connected_runtime = await provider.connect_sandbox(
        sandbox_id="sbx_created",
        timeout_seconds=300,
    )

    assert created_runtime.workspace_root == "/workspace"
    assert connected_runtime is not None
    assert connected_runtime.workspace_root == "/workspace"
    assert created.files.make_dir_calls == ["/workspace"]
    assert connected.files.make_dir_calls == ["/workspace"]


@pytest.mark.asyncio
async def test_local_workspace_persistence_rejects_symlink_escapes() -> None:
    provider = LocalRuntimeSandboxProvider()
    object_store = InMemoryObjectStore()
    workspace_store = ObjectStoreSessionWorkspaceStore(
        bucket="workspace-bucket",
        object_store=object_store,
    )
    sandbox = await provider.create_sandbox(
        session_id="sess_123",
        message_id="msg_123",
        attempt=1,
        envs={},
        metadata={},
        timeout_seconds=60,
    )
    try:
        result = await sandbox.run_command(
            command=(
                sys.executable,
                "-c",
                "from pathlib import Path; Path('escape').symlink_to('/etc/hosts')",
            ),
            envs={},
            timeout_seconds=5.0,
        )
        assert result.exit_code == 0

        with pytest.raises(ValueError, match="workspace root"):
            await workspace_store.persist_workspace(
                session_id="sess_123",
                sandbox=sandbox,
            )
    finally:
        await sandbox.close()
