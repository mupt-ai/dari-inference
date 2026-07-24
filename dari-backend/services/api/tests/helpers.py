"""Reusable helpers for API service tests."""

from __future__ import annotations

import asyncio
import base64
from copy import deepcopy
from datetime import UTC, datetime
import hashlib
import io
import tarfile
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic_settings import PydanticBaseSettingsSource
import jwt
import yaml
from sqlalchemy import select

from agent_host.application import OrganizationInvitationEmail, OrganizationService
from agent_host.db import Organization, OrganizationCredential
from agent_host.execution import InMemoryObjectStore
from app.auth import VerifiedSupabaseUser
from app.main import create_app
from app.settings import Settings


class RecordingOrganizationInvitationEmailSender:
    """Test double that records organization invitation emails."""

    def __init__(self) -> None:
        self.sent: list[OrganizationInvitationEmail] = []

    async def send_organization_invitation(
        self,
        invitation: OrganizationInvitationEmail,
    ) -> None:
        self.sent.append(invitation)


class TestSettings(Settings):
    """Settings variant for tests that ignores ambient environment variables."""

    def _validate_production_policy(self) -> None:
        return None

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
        "host": "0.0.0.0",
        "port": 8080,
        "log_level": "INFO",
        "reload": False,
        "api_title": "Dari API",
        "api_version": "0.1.0",
        "docs_enabled": False,
        "openapi_enabled": False,
        "cors_allow_origins": [],
        "request_id_header": "X-Request-Id",
        "database_backend": "sqlite_memory",
        "allow_test_api_keys": True,
        "supabase_url": "https://supabase.test",
        "supabase_publishable_key": "sb_publishable_test",
        "source_snapshot_store_backend": "memory",
        "source_snapshot_bucket": "test-source-snapshots",
        "credentials_cipher_backend": "insecure",
        "file_bucket": "test-files",
        "file_upload_max_size_bytes": 50 * 1024 * 1024,
        "source_snapshot_max_size_bytes": 256 * 1024 * 1024,
        "openrouter_api_key": "test-managed-openrouter-key",
        "fireworks_api_key": "test-managed-fireworks-key",
        "openai_api_key": "test-managed-openai-key",
        "anthropic_api_key": "test-managed-anthropic-key",
        "meta_ai_api_key": "test-managed-meta-ai-key",
        "e2b_api_key": "test-managed-e2b-key",
        "routing_internal_token": "test-routing-internal-token",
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


def install_recording_invitation_email_sender(
    app: FastAPI,
) -> RecordingOrganizationInvitationEmailSender:
    """Replace organization invite email delivery with a recording test double."""
    sender = RecordingOrganizationInvitationEmailSender()
    app.state.organization_service = OrganizationService(
        invitation_email_sender=sender,
    )
    return sender


def build_archive_bytes(
    *,
    name: str = "support-agent",
    harness: str | dict[str, Any] | None = None,
    sandbox: dict[str, Any] | None = None,
    env: dict[str, str] | None = None,
    secrets: list[str] | None = None,
    llm: dict[str, Any] | None = None,
    suffix: bytes = b"",
) -> bytes:
    """Create a small deterministic Flue tar.gz source snapshot."""
    buffer = io.BytesIO()
    manifest: dict[str, Any] = {"name": name}
    if harness is not None:
        if isinstance(harness, str):
            manifest["harness"] = harness
        else:
            manifest["harness"] = harness
    if sandbox:
        sandbox_block: dict[str, Any] = {}
        for field in (
            "provider",
            "provider_api_key_secret",
            "storage_binding",
            "internet_access",
        ):
            if field in sandbox:
                sandbox_block[field] = sandbox[field]
        if "env" in sandbox:
            sandbox_block["env"] = dict(sandbox["env"])
        if "secrets" in sandbox:
            sandbox_block["secrets"] = list(sandbox["secrets"])
        if env:
            sandbox_block["env"] = dict(env)
        if secrets:
            sandbox_block["secrets"] = list(secrets)
        manifest["sandbox"] = sandbox_block
    if llm is not None:
        manifest["llm"] = deepcopy(llm)
    with tarfile.open(
        fileobj=buffer, mode="w:gz", format=tarfile.PAX_FORMAT
    ) as archive:
        files = {
            "dari.yml": yaml.safe_dump(manifest, sort_keys=False).encode("utf-8"),
            "package.json": b'{"type":"module","dependencies":{}}\n',
            f"agents/{name}.ts": b"export default {};\n" + suffix,
        }
        for relative_path, payload in files.items():
            member = tarfile.TarInfo(relative_path)
            member.size = len(payload)
            member.mode = 0o644
            member.mtime = 0
            archive.addfile(member, io.BytesIO(payload))
    return buffer.getvalue()


def build_manifest_payload(**overrides: Any) -> dict[str, object]:
    """Build the normalized Flue manifest payload sent to publish routes."""
    payload: dict[str, object] = {
        "name": "support-agent",
        "harness": {"kind": "flue", "protocol": "dari-runtime-v1"},
        "instructions": None,
        "built_in_tools": [],
        "custom_tools": [],
        "skills": [],
    }
    payload.update(overrides)
    return payload


def build_expected_runtime_metadata(
    runtime_metadata: dict[str, object] | None = None,
    *,
    system_prompt: str = "",
    agent_name: str = "support-agent",
) -> dict[str, object]:
    """Return the runtime metadata persisted for a Flue publish."""
    del system_prompt
    payload: dict[str, object] = (
        {} if runtime_metadata is None else deepcopy(runtime_metadata)
    )
    agent_host = payload.get("agent_host")
    if not isinstance(agent_host, dict):
        agent_host = {}
        payload["agent_host"] = agent_host
    agent_host["flue_runtime"] = {"agent": agent_name}
    return payload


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

    store = client.app.state.object_store
    assert isinstance(store, InMemoryObjectStore)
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
        email_verified: bool = True,
    ) -> None:
        self._tokens[token] = VerifiedSupabaseUser(
            subject=subject,
            email=email,
            display_name=display_name,
            email_verified=email_verified,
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
    email_verified: bool = True,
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
        email_verified=email_verified,
    )
    return token


def ensure_test_manifest_sandbox_credential(
    app: FastAPI,
    *,
    api_key: str = "test-api-key",
    value: str = "e2b-manifest-key",
) -> str:
    """Persist an organization credential named E2B_API_KEY for the test API key."""
    return ensure_test_organization_credential(
        app,
        api_key=api_key,
        name="E2B_API_KEY",
        value=value,
    )


def ensure_test_organization_credential(
    app: FastAPI,
    *,
    api_key: str = "test-api-key",
    name: str,
    value: str,
) -> str:
    """Persist one organization credential for the synthetic test org API key."""

    async def seed() -> str:
        session_factory = app.state.db_session_factory
        organization_service = app.state.organization_service
        credential_service = app.state.organization_credential_service

        async with session_factory() as session:
            auth_context = await organization_service.authenticate_api_key(
                session,
                plaintext_key=api_key,
            )
            if auth_context is None:
                auth_context = await organization_service.ensure_test_api_key(
                    session,
                    plaintext_key=api_key,
                )
            organization = await session.get(Organization, auth_context.organization_id)
            if organization is None:
                raise RuntimeError(
                    f"Unknown test organization {auth_context.organization_id!r}."
                )

            existing = (
                await session.execute(
                    select(OrganizationCredential).where(
                        OrganizationCredential.organization_id == organization.id,
                        OrganizationCredential.name == name,
                    )
                )
            ).scalar_one_or_none()
            ciphertext = await credential_service._cipher.encrypt(value)
            now = datetime.now(tz=UTC)
            if existing is None:
                session.add(
                    OrganizationCredential(
                        id=f"cred_{name.lower()}_{api_key.replace('-', '_')}",
                        organization_id=organization.id,
                        name=name,
                        ciphertext=ciphertext,
                        kms_key_name=credential_service._cipher.key_name,
                        value_fingerprint=hashlib.sha256(
                            value.encode("utf-8")
                        ).hexdigest(),
                        created_by_user_id=organization.created_by_user_id,
                        updated_by_user_id=organization.created_by_user_id,
                        created_at=now,
                        updated_at=now,
                        last_used_at=None,
                        deleted_at=None,
                    )
                )
            else:
                existing.ciphertext = ciphertext
                existing.kms_key_name = credential_service._cipher.key_name
                existing.value_fingerprint = hashlib.sha256(
                    value.encode("utf-8")
                ).hexdigest()
                existing.updated_by_user_id = organization.created_by_user_id
                existing.updated_at = now
                existing.deleted_at = None
            await session.commit()
            return name

    return asyncio.run(seed())
