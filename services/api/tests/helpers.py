"""Reusable helpers for API service tests."""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic_settings import PydanticBaseSettingsSource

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
        "source_snapshot_store_backend": "memory",
        "source_snapshot_bucket": "test-source-snapshots",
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
