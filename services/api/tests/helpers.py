"""Reusable helpers for API service tests."""

from __future__ import annotations

import asyncio
import base64
from copy import deepcopy
from datetime import UTC, datetime
import json
import hashlib
import io
import tarfile
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic_settings import PydanticBaseSettingsSource
import jwt
from sqlalchemy import select

from agent_host.db import ExecutionBackend, Organization, OrganizationCredential
from agent_host.domain import ExecutionBackendProvider, ExecutionBackendStatus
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
        "temporal_client_backend": "in_memory",
        "allow_test_api_keys": True,
        "supabase_url": "https://supabase.test",
        "supabase_publishable_key": "sb_publishable_test",
        "source_snapshot_store_backend": "memory",
        "source_snapshot_bucket": "test-source-snapshots",
        "credentials_cipher_backend": "insecure",
        "runtime_image_builder_backend": "memory",
        "runtime_image_repository_url": (
            "us-central1-docker.pkg.dev/test-project/agent-host"
        ),
        "runtime_image_build_timeout_seconds": 1800,
        "file_bucket": "test-files",
        "file_upload_max_size_bytes": 50 * 1024 * 1024,
        "temporal_address": "temporal.example:7233",
        "temporal_namespace": "test",
        "temporal_task_queue": "dari-sessions-test",
        "pi_kernel_temporal_task_queue": "dari-pi-kernel-test",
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


def build_archive_bytes(
    *,
    harness: str = "pi",
    sandbox: dict[str, str] | None = None,
    env: dict[str, str] | None = None,
    secrets: list[str] | None = None,
    llm: dict[str, str] | None = None,
    suffix: bytes = b"",
) -> bytes:
    """Create a small deterministic managed-bundle tar.gz source snapshot."""
    buffer = io.BytesIO()
    manifest_lines = [
        "name: support-agent",
        f"harness: {harness}",
        "instructions:",
        "  system: prompts/system.md",
        "runtime:",
        "  dockerfile: Dockerfile",
    ]
    if sandbox:
        manifest_lines.extend(
            [
                "sandbox:",
                f"  provider: {sandbox['provider']}",
                f"  provider_api_key_secret: {sandbox['provider_api_key_secret']}",
            ]
        )
    if llm:
        manifest_lines.extend(
            [
                "llm:",
                f"  model: {llm['model']}",
                f"  base_url: {llm['base_url']}",
                f"  api_key_secret: {llm['api_key_secret']}",
            ]
        )
    manifest_lines.extend(
        [
            "tools:",
            "  - name: repo_search",
            "    path: tools/repo_search",
            "    kind: main",
            "  - name: sandbox.exec",
            "    kind: ephemeral",
            "skills:",
            "  - name: review",
            "    path: skills/review",
        ]
    )
    if env:
        manifest_lines.append("env:")
        for key, value in env.items():
            manifest_lines.append(f"  {key}: {value}")
    if secrets:
        manifest_lines.append("secrets:")
        for name in secrets:
            manifest_lines.append(f"  - {name}")
    with tarfile.open(
        fileobj=buffer, mode="w:gz", format=tarfile.PAX_FORMAT
    ) as archive:
        files = {
            "dari.yml": ("\n".join(manifest_lines) + "\n").encode("utf-8"),
            "Dockerfile": b"FROM node:20-bookworm\nWORKDIR /bundle\nCOPY . /bundle\n",
            "prompts/system.md": b"You are a managed API test bundle.\n",
            "skills/review/SKILL.md": (
                "\n".join(
                    [
                        "---",
                        "name: review",
                        "description: Review code changes.",
                        "---",
                        "",
                        "Review the current code changes.",
                    ]
                )
                + "\n"
            ).encode("utf-8"),
            "tools/repo_search/tool.yml": (
                "\n".join(
                    [
                        "name: repo_search",
                        "description: Search the repository for matching content.",
                        "input_schema: input.schema.json",
                        "runtime: typescript",
                        "handler: handler.ts:main",
                    ]
                )
                + "\n"
            ).encode("utf-8"),
            "tools/repo_search/handler.ts": (
                b"export async function main() { return { matches: [] }; }\n" + suffix
            ),
            "tools/repo_search/input.schema.json": (
                b'{"type":"object","properties":{"query":{"type":"string"}}}'
            ),
        }
        for relative_path, payload in files.items():
            member = tarfile.TarInfo(relative_path)
            member.size = len(payload)
            member.mode = 0o644
            member.mtime = 0
            archive.addfile(member, io.BytesIO(payload))
    return buffer.getvalue()


def build_manifest_payload(**overrides: Any) -> dict[str, object]:
    """Build the normalized managed-bundle payload sent to publish routes."""
    payload: dict[str, object] = {
        "name": "support-agent",
        "harness": "pi",
        "instructions": {"system": "prompts/system.md"},
        "runtime": {"dockerfile": "Dockerfile"},
        "llm": None,
        "built_in_tools": [
            {"name": "sandbox.exec", "execution_mode": "ephemeral"},
        ],
        "custom_tools": [
            {
                "name": "repo_search",
                "source_name": "repo_search",
                "source_path": "tools/repo_search",
                "description": "Search the repository for matching content.",
                "input_schema": "tools/repo_search/input.schema.json",
                "runtime": "typescript",
                "handler": "tools/repo_search/handler.ts:main",
                "execution_mode": "main",
            }
        ],
        "skills": [
            {
                "name": "review",
                "source_path": "skills/review",
                "skill_file": "skills/review/SKILL.md",
                "description": "Review code changes.",
            }
        ],
    }
    payload.update(overrides)
    if payload.get("llm") is None:
        payload.pop("llm", None)
    return payload


def build_expected_runtime_metadata(
    runtime_metadata: dict[str, object] | None = None,
    *,
    system_prompt: str = "You are a managed API test bundle.\n",
) -> dict[str, object]:
    """Return the runtime metadata persisted after publish-time prompt injection."""
    expected = {} if runtime_metadata is None else deepcopy(runtime_metadata)
    agent_host = expected.setdefault("agent_host", {})
    assert isinstance(agent_host, dict)
    managed_resources = agent_host.setdefault("managed_resources", {})
    assert isinstance(managed_resources, dict)
    managed_resources["system_prompt"] = system_prompt
    return expected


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


def ensure_test_execution_backend(
    app: FastAPI,
    *,
    api_key: str = "test-api-key",
    execution_backend_id: str | None = None,
) -> str:
    """Persist a ready execution backend for the synthetic test org API key."""

    async def seed() -> str:
        session_factory = app.state.db_session_factory
        organization_service = app.state.organization_service
        execution_backend_service = app.state.execution_backend_service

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

            backend_id = (
                execution_backend_id or f"execb_test_{api_key.replace('-', '_')}"
            )
            existing = await session.get(ExecutionBackend, backend_id)
            if existing is not None:
                return existing.id

            credential_name = (
                "E2B_API_KEY_"
                + hashlib.sha256(api_key.encode("utf-8")).hexdigest()[:12].upper()
            )
            plaintext_credential = f"e2b_api_for_{api_key}"
            credential = (
                await session.execute(
                    select(OrganizationCredential).where(
                        OrganizationCredential.organization_id == organization.id,
                        OrganizationCredential.name == credential_name,
                    )
                )
            ).scalar_one_or_none()
            credential_ciphertext = await execution_backend_service._cipher.encrypt(
                plaintext_credential
            )
            plaintext_config = json.dumps(
                {"api_key_credential_name": credential_name},
                separators=(",", ":"),
            )
            ciphertext = await execution_backend_service._cipher.encrypt(
                plaintext_config
            )
            now = datetime.now(tz=UTC)
            if credential is None:
                session.add(
                    OrganizationCredential(
                        id=f"cred_test_{api_key.replace('-', '_')}",
                        organization_id=organization.id,
                        name=credential_name,
                        ciphertext=credential_ciphertext,
                        kms_key_name=execution_backend_service._cipher.key_name,
                        value_fingerprint=hashlib.sha256(
                            plaintext_credential.encode("utf-8")
                        ).hexdigest(),
                        created_by_user_id=organization.created_by_user_id,
                        updated_by_user_id=organization.created_by_user_id,
                        created_at=now,
                        updated_at=now,
                        last_used_at=None,
                        deleted_at=None,
                    )
                )
            session.add(
                ExecutionBackend(
                    id=backend_id,
                    organization_id=organization.id,
                    name="Test E2B Backend",
                    provider=ExecutionBackendProvider.E2B,
                    status=ExecutionBackendStatus.READY,
                    status_reason=None,
                    ciphertext=ciphertext,
                    kms_key_name=execution_backend_service._cipher.key_name,
                    config_fingerprint=hashlib.sha256(
                        plaintext_config.encode("utf-8")
                    ).hexdigest(),
                    created_by_user_id=organization.created_by_user_id,
                    updated_by_user_id=organization.created_by_user_id,
                    created_at=now,
                    updated_at=now,
                    last_validated_at=now,
                    last_used_at=None,
                    deleted_at=None,
                )
            )
            await session.commit()
            return backend_id

    return asyncio.run(seed())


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
