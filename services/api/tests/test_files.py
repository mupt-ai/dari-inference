from __future__ import annotations

import asyncio
import hashlib

from fastapi.testclient import TestClient

from agent_host.db import File
from agent_host.execution import InMemoryObjectStore
from tests.helpers import build_test_app


def _organization_id(api_key: str) -> str:
    digest = hashlib.sha256(api_key.encode("utf-8")).hexdigest()
    return f"org_test_{digest[:12]}"


async def _load_file(app, file_id: str) -> File | None:
    async with app.state.db_session_factory() as session:
        return await session.get(File, file_id)


async def _read_uploaded_bytes(app, *, bucket: str, object_key: str) -> bytes:
    store = app.state.source_snapshot_object_store
    assert isinstance(store, InMemoryObjectStore)
    return b"".join(
        [
            chunk
            async for chunk in store.read_object_chunks(
                bucket=bucket,
                object_key=object_key,
            )
        ]
    )


def test_upload_file_stores_metadata_and_bytes() -> None:
    app = build_test_app()

    with TestClient(app) as client:
        response = client.post(
            "/v1/files",
            headers={"Authorization": "Bearer test-api-key"},
            files={"file": ("../../ticket.txt", b"hello world", "text/plain")},
        )

        assert response.status_code == 201
        payload = response.json()
        stored_file = asyncio.run(_load_file(app, payload["id"]))
        stored_bytes = asyncio.run(
            _read_uploaded_bytes(
                app,
                bucket="test-files",
                object_key=f"files/{payload['id']}",
            )
        )

    assert payload["id"].startswith("file_")
    assert payload["filename"] == "ticket.txt"
    assert payload["size_bytes"] == 11
    assert stored_file is not None
    assert stored_file.filename == "ticket.txt"
    assert stored_file.size_bytes == 11
    assert stored_file.content_type == "text/plain"
    assert stored_file.bucket == "test-files"
    assert stored_file.storage_key == f"files/{payload['id']}"
    assert stored_file.created_by_principal_id == _organization_id("test-api-key")
    assert stored_bytes == b"hello world"


def test_upload_file_requires_bearer_auth() -> None:
    with TestClient(build_test_app()) as client:
        response = client.post(
            "/v1/files",
            files={"file": ("ticket.txt", b"hello world", "text/plain")},
        )

    assert response.status_code == 401
    assert response.json()["detail"] == "Missing or invalid API key"


def test_upload_file_rejects_missing_form_part() -> None:
    with TestClient(build_test_app()) as client:
        response = client.post(
            "/v1/files",
            headers={"Authorization": "Bearer test-api-key"},
        )

    assert response.status_code == 422
    assert response.json()["detail"] == "Request validation failed"


def test_upload_file_rejects_empty_filename_part() -> None:
    with TestClient(build_test_app()) as client:
        response = client.post(
            "/v1/files",
            headers={"Authorization": "Bearer test-api-key"},
            files={"file": ("", b"hello world", "text/plain")},
        )

    assert response.status_code == 422
    assert response.json()["detail"] == "Request validation failed"


def test_upload_file_rejects_payload_over_size_limit() -> None:
    app = build_test_app(file_upload_max_size_bytes=5)

    with TestClient(app) as client:
        response = client.post(
            "/v1/files",
            headers={"Authorization": "Bearer test-api-key"},
            files={"file": ("ticket.txt", b"hello world", "text/plain")},
        )

    assert response.status_code == 413
    assert "maximum allowed size" in response.json()["detail"]
