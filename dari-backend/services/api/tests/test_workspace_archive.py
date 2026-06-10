from __future__ import annotations

from agent_host.application import (
    WorkspaceArchivePathError,
    WorkspaceArchiveUnavailableError,
)
from agent_host.execution import WorkspaceArchive
from tests.helpers import build_test_client


class FakeWorkspaceArchiveService:
    def __init__(self, *, exc: Exception | None = None) -> None:
        self.exc = exc
        self.calls: list[dict[str, object]] = []

    async def create_workspace_archive(
        self,
        session,
        *,
        session_id: str,
        principal_id: str,
        paths: list[str],
    ) -> WorkspaceArchive:
        self.calls.append(
            {"session_id": session_id, "principal_id": principal_id, "paths": paths}
        )
        if self.exc is not None:
            raise self.exc
        return WorkspaceArchive(
            data=b"zip-bytes",
            filename=f"workspace-{session_id}.zip",
            size_bytes=len(b"zip-bytes"),
        )


def test_download_workspace_archive_returns_zip_response() -> None:
    with build_test_client() as client:
        fake_service = FakeWorkspaceArchiveService()
        client.app.state.workspace_archive_service = fake_service

        response = client.get(
            "/v1/sessions/sess_123/workspace.zip?path=reports&path=logs",
            headers={"Authorization": "Bearer test-api-key"},
        )

    assert response.status_code == 200
    assert response.content == b"zip-bytes"
    assert response.headers["content-type"] == "application/zip"
    assert (
        response.headers["content-disposition"]
        == 'attachment; filename="workspace-sess_123.zip"'
    )
    assert fake_service.calls == [
        {
            "session_id": "sess_123",
            "principal_id": "org_test_4c806362b613",
            "paths": ["reports", "logs"],
        }
    ]


def test_download_workspace_archive_requires_auth() -> None:
    with build_test_client() as client:
        response = client.get("/v1/sessions/sess_123/workspace.zip")

    assert response.status_code == 401


def test_download_workspace_archive_maps_path_errors() -> None:
    with build_test_client() as client:
        client.app.state.workspace_archive_service = FakeWorkspaceArchiveService(
            exc=WorkspaceArchivePathError("bad path")
        )

        response = client.get(
            "/v1/sessions/sess_123/workspace.zip?path=../secret",
            headers={"Authorization": "Bearer test-api-key"},
        )

    assert response.status_code == 400
    assert response.json()["detail"] == "bad path"


def test_download_workspace_archive_maps_unavailable_errors() -> None:
    with build_test_client() as client:
        client.app.state.workspace_archive_service = FakeWorkspaceArchiveService(
            exc=WorkspaceArchiveUnavailableError("not ready")
        )

        response = client.get(
            "/v1/sessions/sess_123/workspace.zip",
            headers={"Authorization": "Bearer test-api-key"},
        )

    assert response.status_code == 409
    assert response.json()["detail"] == "not ready"
