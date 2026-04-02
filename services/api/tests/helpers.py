"""Reusable helpers for API service tests."""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.main import create_app
from app.settings import Settings


def build_settings(**overrides: Any) -> Settings:
    """Build service settings for tests with sensible defaults."""
    defaults = {
        "app_env": "test",
        "docs_enabled": False,
        "openapi_enabled": False,
    }
    defaults.update(overrides)
    return Settings(**defaults)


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
