from __future__ import annotations

import pytest

from agent_host.execution import (
    InMemoryObjectStore,
    LocalRuntimeSandboxProvider,
    ObjectStoreSessionWorkspaceStore,
)


@pytest.mark.asyncio
async def test_workspace_store_persists_and_restores_workspace_files() -> None:
    object_store = InMemoryObjectStore()
    workspace_store = ObjectStoreSessionWorkspaceStore(
        bucket="workspace-bucket",
        object_store=object_store,
    )
    provider = LocalRuntimeSandboxProvider()
    source = await provider.create_sandbox(
        session_id="sess_123",
        message_id="msg_123",
        attempt=1,
        envs={},
        metadata={},
        timeout_seconds=60,
    )
    restored = await provider.create_sandbox(
        session_id="sess_123",
        message_id="msg_124",
        attempt=1,
        envs={},
        metadata={},
        timeout_seconds=60,
    )
    try:
        await source.write_file("notes/a.txt", b"hello")
        await source.write_file("reply.md", b"done")

        await workspace_store.persist_workspace(
            session_id="sess_123",
            sandbox=source,
        )
        await workspace_store.restore_workspace(
            session_id="sess_123",
            sandbox=restored,
        )

        assert await restored.read_file("notes/a.txt") == b"hello"
        assert await restored.read_file("reply.md") == b"done"
    finally:
        await source.close()
        await restored.close()


@pytest.mark.asyncio
async def test_workspace_store_lists_root_and_nested_paths() -> None:
    object_store = InMemoryObjectStore()
    workspace_store = ObjectStoreSessionWorkspaceStore(
        bucket="workspace-bucket",
        object_store=object_store,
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
    try:
        await sandbox.write_file("notes/a.txt", b"hello")
        await sandbox.write_file("reply.md", b"done")
        await workspace_store.persist_workspace(
            session_id="sess_123",
            sandbox=sandbox,
        )

        root = await workspace_store.list_directory(session_id="sess_123")
        notes = await workspace_store.list_directory(
            session_id="sess_123",
            path="/notes",
        )

        assert root.path == "/"
        assert [(entry.path, entry.entry_type) for entry in root.entries] == [
            ("/notes", "directory"),
            ("/reply.md", "file"),
        ]
        assert notes.path == "/notes"
        assert [(entry.path, entry.entry_type) for entry in notes.entries] == [
            ("/notes/a.txt", "file")
        ]
    finally:
        await sandbox.close()


@pytest.mark.asyncio
async def test_workspace_store_reports_missing_and_invalid_paths() -> None:
    object_store = InMemoryObjectStore()
    workspace_store = ObjectStoreSessionWorkspaceStore(
        bucket="workspace-bucket",
        object_store=object_store,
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
    try:
        await sandbox.write_file("reply.md", b"done")
        await workspace_store.persist_workspace(
            session_id="sess_123",
            sandbox=sandbox,
        )

        with pytest.raises(NotADirectoryError):
            await workspace_store.list_directory(
                session_id="sess_123",
                path="/reply.md",
            )
        with pytest.raises(FileNotFoundError):
            await workspace_store.list_directory(
                session_id="sess_123",
                path="/missing",
            )
        with pytest.raises(ValueError):
            await workspace_store.list_directory(
                session_id="sess_123",
                path="../escape",
            )
    finally:
        await sandbox.close()
