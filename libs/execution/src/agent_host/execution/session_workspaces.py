"""Durable session workspace persistence."""

from __future__ import annotations

from dataclasses import dataclass

from agent_host.domain import (
    join_workspace_path,
    normalize_workspace_path,
    public_workspace_path,
)

from .object_store import ObjectStore
from .sandboxes import RuntimeSandbox, WorkspaceEntry

DEFAULT_WORKSPACE_PREFIX = "session-workspaces"


@dataclass(frozen=True, slots=True)
class WorkspaceListing:
    """Directory listing for a session workspace path."""

    path: str
    entries: tuple[WorkspaceEntry, ...]


class SessionWorkspaceStore:
    """Durable backing store for session workspaces."""

    async def restore_workspace(
        self,
        *,
        session_id: str,
        sandbox: RuntimeSandbox,
    ) -> None:
        raise NotImplementedError

    async def persist_workspace(
        self,
        *,
        session_id: str,
        sandbox: RuntimeSandbox,
    ) -> None:
        raise NotImplementedError

    async def list_directory(
        self,
        *,
        session_id: str,
        path: str = "",
    ) -> WorkspaceListing:
        raise NotImplementedError


class ObjectStoreSessionWorkspaceStore(SessionWorkspaceStore):
    """Persist session workspaces in the shared object store."""

    def __init__(
        self,
        *,
        bucket: str,
        object_store: ObjectStore,
        prefix: str = DEFAULT_WORKSPACE_PREFIX,
    ) -> None:
        self._bucket = bucket
        self._object_store = object_store
        self._prefix = prefix.strip("/")

    async def restore_workspace(
        self,
        *,
        session_id: str,
        sandbox: RuntimeSandbox,
    ) -> None:
        workspace_prefix = self._workspace_prefix(session_id)
        for entry in await self._object_store.list_objects(
            bucket=self._bucket,
            prefix=workspace_prefix,
        ):
            relative_path = entry.object_key.removeprefix(workspace_prefix)
            payload = b"".join(
                [
                    chunk
                    async for chunk in self._object_store.read_object_chunks(
                        bucket=self._bucket,
                        object_key=entry.object_key,
                    )
                ]
            )
            await sandbox.write_file(relative_path, payload)

    async def persist_workspace(
        self,
        *,
        session_id: str,
        sandbox: RuntimeSandbox,
    ) -> None:
        workspace_prefix = self._workspace_prefix(session_id)
        existing_objects = await self._object_store.list_objects(
            bucket=self._bucket,
            prefix=workspace_prefix,
        )
        for entry in existing_objects:
            await self._object_store.delete_object(
                bucket=self._bucket,
                object_key=entry.object_key,
            )

        for entry in await sandbox.list_tree():
            if entry.entry_type != "file":
                continue
            assert entry.path
            await self._object_store.write_object(
                bucket=self._bucket,
                object_key=f"{workspace_prefix}{entry.path}",
                content_type="application/octet-stream",
                payload=await sandbox.read_file(entry.path),
            )

    async def list_directory(
        self,
        *,
        session_id: str,
        path: str = "",
    ) -> WorkspaceListing:
        normalized_path = normalize_workspace_path(path)
        entries = await self._object_store.list_objects(
            bucket=self._bucket,
            prefix=self._workspace_prefix(session_id),
        )
        immediate_entries: dict[str, WorkspaceEntry] = {}
        path_prefix = f"{normalized_path}/" if normalized_path else ""
        matched_exact_file = False
        for object_entry in entries:
            relative_path = object_entry.object_key.removeprefix(
                self._workspace_prefix(session_id)
            )
            normalized_relative = normalize_workspace_path(relative_path)
            if normalized_path:
                if normalized_relative == normalized_path:
                    matched_exact_file = True
                    continue
                if not normalized_relative.startswith(path_prefix):
                    continue
                remainder = normalized_relative.removeprefix(path_prefix)
            else:
                remainder = normalized_relative
            if not remainder:
                continue
            head, _, tail = remainder.partition("/")
            child_path = join_workspace_path(normalized_path, head)
            public_path = public_workspace_path(child_path)
            if tail:
                immediate_entries.setdefault(
                    child_path,
                    WorkspaceEntry(
                        path=public_path,
                        name=head,
                        entry_type="directory",
                        size_bytes=None,
                    ),
                )
                continue
            immediate_entries[child_path] = WorkspaceEntry(
                path=public_path,
                name=head,
                entry_type="file",
                size_bytes=object_entry.size_bytes,
            )

        if normalized_path and matched_exact_file and not immediate_entries:
            raise NotADirectoryError(normalized_path)
        if normalized_path and not matched_exact_file and not immediate_entries:
            raise FileNotFoundError(normalized_path)

        sorted_entries = tuple(
            sorted(
                immediate_entries.values(),
                key=lambda entry: (entry.entry_type != "directory", entry.path),
            )
        )
        return WorkspaceListing(
            path=public_workspace_path(normalized_path),
            entries=sorted_entries,
        )

    def _workspace_prefix(self, session_id: str) -> str:
        normalized_session_id = session_id.strip()
        if not normalized_session_id:
            raise ValueError("session_id must be non-empty.")
        return f"{self._prefix}/{normalized_session_id}/"
