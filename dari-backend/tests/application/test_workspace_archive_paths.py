from __future__ import annotations

from types import SimpleNamespace

import pytest

from agent_host.application.errors import (
    SessionAccessError,
    SessionNotFoundError,
    WorkspaceArchivePathError,
    WorkspaceArchiveUnavailableError,
)
from agent_host.application import workspace_archives
from agent_host.application.workspace_archives import (
    WorkspaceArchiveService,
    normalize_workspace_archive_paths,
)
from agent_host.domain import SessionSandboxStatus
from agent_host.execution.workspace_archive import (
    WorkspaceArchive,
    WorkspaceArchiveError,
    WorkspaceArchivePathError as ExecutionWorkspaceArchivePathError,
)


@pytest.mark.parametrize(
    ("paths", "expected"),
    [
        ([], []),
        (["", "logs"], [""]),
        ([".", "logs"], [""]),
        (["/", "logs"], [""]),
        (["/workspace", "logs"], [""]),
        (["/workspace/", "logs"], [""]),
        (["logs", "logs", "/workspace/reports"], ["logs", "reports"]),
        ([" nested/path "], ["nested/path"]),
        (["/workspace/logs/./today"], ["logs/today"]),
    ],
)
def test_normalize_workspace_archive_paths(
    paths: list[str], expected: list[str]
) -> None:
    assert normalize_workspace_archive_paths(paths) == expected


@pytest.mark.parametrize(
    "path",
    [
        "/etc/passwd",
        "/workspace/../secret",
        "/workspace/logs/../secret",
    ],
)
def test_normalize_workspace_archive_paths_rejects_escape_paths(path: str) -> None:
    with pytest.raises(WorkspaceArchivePathError, match="within /workspace|relative"):
        normalize_workspace_archive_paths([path])


class _FakeSession:
    def __init__(self, sandbox_record: object | None) -> None:
        self.sandbox_record = sandbox_record

    async def execute(self, statement: object) -> object:
        return SimpleNamespace(scalar_one_or_none=lambda: self.sandbox_record)


class _FakeSandboxManager:
    async def connect_existing_session_sandbox(self, *, session_sandbox_id: str):
        return SimpleNamespace(sandbox=SimpleNamespace(id=session_sandbox_id))


@pytest.mark.asyncio
async def test_workspace_archive_service_rejects_missing_and_inaccessible_sessions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = WorkspaceArchiveService(
        session_sandbox_manager=_FakeSandboxManager(),
        timeout_seconds=30,
    )

    async def missing_lookup(*args: object, **kwargs: object) -> object:
        return SimpleNamespace(record=None, exists=False)

    monkeypatch.setattr(
        workspace_archives, "lookup_session_for_principal", missing_lookup
    )
    with pytest.raises(SessionNotFoundError):
        await service.create_workspace_archive(
            _FakeSession(None),
            session_id="sess_123",
            principal_id="org_123",
            paths=[],
        )

    async def inaccessible_lookup(*args: object, **kwargs: object) -> object:
        return SimpleNamespace(record=None, exists=True)

    monkeypatch.setattr(
        workspace_archives,
        "lookup_session_for_principal",
        inaccessible_lookup,
    )
    with pytest.raises(SessionAccessError):
        await service.create_workspace_archive(
            _FakeSession(None),
            session_id="sess_123",
            principal_id="org_123",
            paths=[],
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("sandbox_record", "message"),
    [
        (None, "no workspace sandbox"),
        (
            SimpleNamespace(
                id="sandbox_123",
                status=SessionSandboxStatus.CLOSED,
                provider_handle_json={},
            ),
            "closed",
        ),
        (
            SimpleNamespace(
                id="sandbox_123",
                status=SessionSandboxStatus.ERROR,
                provider_handle_json={},
            ),
            "error",
        ),
        (
            SimpleNamespace(
                id="sandbox_123",
                status=SessionSandboxStatus.ACTIVE,
                provider_handle_json=None,
            ),
            "not reconnectable",
        ),
    ],
)
async def test_workspace_archive_service_rejects_unavailable_sandboxes(
    monkeypatch: pytest.MonkeyPatch,
    sandbox_record: object | None,
    message: str,
) -> None:
    service = WorkspaceArchiveService(
        session_sandbox_manager=_FakeSandboxManager(),
        timeout_seconds=30,
    )

    async def found_lookup(*args: object, **kwargs: object) -> object:
        return SimpleNamespace(record=object(), exists=True)

    monkeypatch.setattr(
        workspace_archives, "lookup_session_for_principal", found_lookup
    )

    with pytest.raises(WorkspaceArchiveUnavailableError, match=message):
        await service.create_workspace_archive(
            _FakeSession(sandbox_record),
            session_id="sess_123",
            principal_id="org_123",
            paths=[],
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("builder_exc", "expected_error"),
    [
        (
            ExecutionWorkspaceArchivePathError("bad path"),
            WorkspaceArchivePathError,
        ),
        (WorkspaceArchiveError("sandbox failed"), WorkspaceArchiveUnavailableError),
        (RuntimeError("connect failed"), WorkspaceArchiveUnavailableError),
    ],
)
async def test_workspace_archive_service_translates_archive_errors(
    monkeypatch: pytest.MonkeyPatch,
    builder_exc: Exception,
    expected_error: type[Exception],
) -> None:
    service = WorkspaceArchiveService(
        session_sandbox_manager=_FakeSandboxManager(),
        timeout_seconds=30,
    )
    sandbox_record = SimpleNamespace(
        id="sandbox_123",
        status=SessionSandboxStatus.ACTIVE,
        provider_handle_json={},
    )

    async def found_lookup(*args: object, **kwargs: object) -> object:
        return SimpleNamespace(record=object(), exists=True)

    async def failing_builder(*args: object, **kwargs: object) -> WorkspaceArchive:
        raise builder_exc

    monkeypatch.setattr(
        workspace_archives, "lookup_session_for_principal", found_lookup
    )
    monkeypatch.setattr(
        workspace_archives,
        "build_workspace_zip_archive",
        failing_builder,
    )

    with pytest.raises(expected_error, match=str(builder_exc)):
        await service.create_workspace_archive(
            _FakeSession(sandbox_record),
            session_id="sess_123",
            principal_id="org_123",
            paths=["logs"],
        )


@pytest.mark.asyncio
async def test_workspace_archive_service_returns_archive(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = WorkspaceArchiveService(
        session_sandbox_manager=_FakeSandboxManager(),
        timeout_seconds=30,
    )
    sandbox_record = SimpleNamespace(
        id="sandbox_123",
        status=SessionSandboxStatus.ACTIVE,
        provider_handle_json={},
    )

    async def found_lookup(*args: object, **kwargs: object) -> object:
        return SimpleNamespace(record=object(), exists=True)

    async def builder(*args: object, **kwargs: object) -> WorkspaceArchive:
        assert kwargs["paths"] == ["logs"]
        assert kwargs["timeout_seconds"] == 30
        return WorkspaceArchive(
            data=b"zip",
            filename="workspace-sess_123.zip",
            size_bytes=3,
        )

    monkeypatch.setattr(
        workspace_archives, "lookup_session_for_principal", found_lookup
    )
    monkeypatch.setattr(workspace_archives, "build_workspace_zip_archive", builder)

    archive = await service.create_workspace_archive(
        _FakeSession(sandbox_record),
        session_id="sess_123",
        principal_id="org_123",
        paths=["logs"],
    )

    assert archive.data == b"zip"
