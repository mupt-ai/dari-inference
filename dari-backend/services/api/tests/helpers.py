"""Reusable helpers for API service tests."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
import hashlib
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic_settings import PydanticBaseSettingsSource
import jwt
from sqlalchemy import select

from agent_host.application import OrganizationInvitationEmail, OrganizationService
from agent_host.db import Organization, OrganizationCredential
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
        "object_store_backend": "memory",
        "credentials_cipher_backend": "insecure",
        "fireworks_api_key": "test-managed-fireworks-key",
        "openai_api_key": "test-managed-openai-key",
        "anthropic_api_key": "test-managed-anthropic-key",
        "meta_ai_api_key": "test-managed-meta-ai-key",
        "xai_api_key": "test-managed-xai-key",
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


class FailingBillingService:
    """A routing billing service whose finalize always raises."""

    def __init__(self, error: Exception) -> None:
        self.error = error

    async def finalize(self, _session: object, _payload: object) -> None:
        raise self.error
