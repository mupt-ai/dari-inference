"""Reusable helpers for API service tests."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import tarfile
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic_settings import PydanticBaseSettingsSource
import jwt

from agent_host.execution import InMemorySourceSnapshotObjectStore
from app.auth import VerifiedSupabaseUser
from app.main import create_app
from app.settings import Settings


class TestSettings(Settings):
    """Settings variant for tests that ignores ambient environment variables."""

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[Settings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        """Make service-local tests hermetic by ignoring process-level config."""
        return (init_settings,)


def build_settings(**overrides: Any) -> Settings:
    """Build service settings for tests with sensible defaults."""
    defaults = {
        "app_env": "test",
        "host": "0.0.0.0",
        "port": 8080,
        "log_level": "INFO",
        "api_title": "Dari API",
        "api_version": "0.1.0",
        "docs_enabled": False,
        "openapi_enabled": False,
        "cors_allow_origins": [],
        "request_id_header": "X-Request-Id",
        "supabase_url": "https://supabase.test",
        "supabase_publishable_key": "sb_publishable_test",
        "source_snapshot_store_backend": "memory",
        "source_snapshot_bucket": "test-source-snapshots",
        "file_bucket": "test-files",
        "file_upload_max_size_bytes": 50 * 1024 * 1024,
        "temporal_address": "temporal.example:7233",
        "temporal_namespace": "test",
        "e2b_template": "test-e2b-template",
    }
    defaults.update(overrides)
    return TestSettings(**defaults)


def build_test_app(**overrides: Any) -> FastAPI:
    """Create a test app with optional settings overrides."""
    return create_app(build_settings(**overrides))


def build_test_client(
    *,
    raise_server_exceptions: bool = True,
    **overrides: Any,
) -> TestClient:
    """Create a test client for the API service."""
    app = build_test_app(**overrides)
    return TestClient(
        app,
        raise_server_exceptions=raise_server_exceptions,
    )


def build_archive_bytes(*, suffix: bytes = b"") -> bytes:
    """Create a small deterministic tar.gz source bundle for agent routes."""
    buffer = io.BytesIO()
    with tarfile.open(
        fileobj=buffer, mode="w:gz", format=tarfile.PAX_FORMAT
    ) as archive:
        payload = b'export const agent = { name: "support-agent" };\n' + suffix
        member = tarfile.TarInfo("src/agent.ts")
        member.size = len(payload)
        member.mode = 0o644
        member.mtime = 0
        archive.addfile(member, io.BytesIO(payload))
    return buffer.getvalue()


def build_upload_payload(archive_bytes: bytes) -> dict[str, object]:
    """Build an inline upload payload for API tests."""
    return {
        "type": "upload",
        "format": "tar.gz",
        "sha256": hashlib.sha256(archive_bytes).hexdigest(),
        "size_bytes": len(archive_bytes),
        "file_count": 1,
        "bundle_base64": base64.b64encode(archive_bytes).decode("ascii"),
        "metadata": {
            "commit_sha": "deadbeef",
            "github_run_id": "42",
        },
    }


def build_reserve_payload(archive_bytes: bytes) -> dict[str, object]:
    """Build a source snapshot reservation payload for API tests."""
    return {
        "format": "tar.gz",
        "sha256": hashlib.sha256(archive_bytes).hexdigest(),
        "size_bytes": len(archive_bytes),
        "metadata": {
            "commit_sha": "deadbeef",
            "github_run_id": "42",
        },
    }


def create_ready_source_snapshot(
    *,
    client: TestClient,
    archive_bytes: bytes,
    api_key: str = "test-api-key",
) -> str:
    """Reserve, upload, and finalize a ready source snapshot in test apps."""
    reserve = client.post(
        "/v1/source-snapshots",
        headers={"Authorization": f"Bearer {api_key}"},
        json=build_reserve_payload(archive_bytes),
    )
    assert reserve.status_code == 201
    reserved_payload = reserve.json()

    store = client.app.state.source_snapshot_object_store
    assert isinstance(store, InMemorySourceSnapshotObjectStore)
    asyncio.run(store.upload_bytes(reserved_payload["upload_url"], archive_bytes))

    finalized = client.post(
        f"/v1/source-snapshots/{reserved_payload['source_snapshot_id']}/finalize",
        headers={"Authorization": f"Bearer {api_key}"},
    )
    assert finalized.status_code == 200
    assert finalized.json()["status"] == "ready"
    return reserved_payload["source_snapshot_id"]


class StaticSupabaseJwtVerifier:
    """Simple token-to-user verifier for management route tests."""

    def __init__(self) -> None:
        self._tokens: dict[str, VerifiedSupabaseUser] = {}

    def add_token(
        self,
        *,
        token: str,
        subject: str,
        email: str,
        display_name: str | None = None,
    ) -> None:
        self._tokens[token] = VerifiedSupabaseUser(
            subject=subject,
            email=email,
            display_name=display_name,
        )

    def verify_access_token(self, token: str) -> VerifiedSupabaseUser:
        if token not in self._tokens:
            raise jwt.InvalidTokenError("Unknown test user token.")
        return self._tokens[token]


def install_test_supabase_user(
    app: FastAPI,
    *,
    token: str = "header.payload.signature",
    subject: str = "sup_user_123",
    email: str = "user@example.test",
    display_name: str | None = "User",
) -> str:
    """Install or extend a static Supabase verifier on a test app."""
    verifier = getattr(app.state, "supabase_jwt_verifier", None)
    if not isinstance(verifier, StaticSupabaseJwtVerifier):
        verifier = StaticSupabaseJwtVerifier()
        app.state.supabase_jwt_verifier = verifier
    verifier.add_token(
        token=token,
        subject=subject,
        email=email,
        display_name=display_name,
    )
    return token
