"""Reusable helpers for API service tests."""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic_settings import PydanticBaseSettingsSource
import jwt

from agent_host.application import OrganizationInvitationEmail, OrganizationService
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
        # Nothing listens on the discard port, so key checks fail fast and the
        # key saves as unchecked; no test reaches a real provider.
        "routing_url": "http://127.0.0.1:9",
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
        email: str | None,
        phone: str | None = None,
        display_name: str | None = None,
    ) -> None:
        self._tokens[token] = VerifiedSupabaseUser(
            subject=subject,
            email=email,
            phone=phone,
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
    email: str | None = "user@example.test",
    phone: str | None = None,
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
        phone=phone,
        display_name=display_name,
    )
    return token
