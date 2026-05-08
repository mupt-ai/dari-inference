from __future__ import annotations

import pytest
from pydantic import ValidationError

from agent_host.contracts import (
    DEFAULT_SANDBOX_TIMEOUT_SECONDS,
    DEFAULT_SESSION_IDLE_TIMEOUT_SECONDS,
)
from app.settings import Settings


def test_settings_require_temporal_address_and_namespace() -> None:
    with pytest.raises(ValidationError):
        Settings(
            credentials_cipher_backend="insecure",
            temporal_namespace="default",
        )

    with pytest.raises(ValidationError):
        Settings(
            credentials_cipher_backend="insecure",
            temporal_address="localhost:7233",
        )


def test_settings_default_temporal_task_queue_is_generic() -> None:
    settings = Settings(
        credentials_cipher_backend="insecure",
        temporal_address="localhost:7233",
        temporal_namespace="default",
        source_snapshot_store_backend="memory",
    )

    assert settings.temporal_task_queue == "dari-sessions"


def test_settings_expose_production_policy_environment() -> None:
    base = {
        "credentials_cipher_backend": "insecure",
        "temporal_address": "localhost:7233",
        "temporal_namespace": "default",
        "source_snapshot_store_backend": "memory",
    }

    assert Settings(**base, dari_env="local").is_prod is False
    assert Settings(**base, dari_env="dev").is_prod is False
    assert Settings(**base, dari_env="prod").is_prod is True

    with pytest.raises(ValidationError):
        Settings(**base, dari_env="production")


def test_settings_use_shared_timeout_defaults() -> None:
    settings = Settings(
        credentials_cipher_backend="insecure",
        temporal_address="localhost:7233",
        temporal_namespace="default",
        source_snapshot_store_backend="memory",
    )

    assert settings.session_idle_timeout_seconds == DEFAULT_SESSION_IDLE_TIMEOUT_SECONDS
    assert settings.sandbox_timeout_seconds == DEFAULT_SANDBOX_TIMEOUT_SECONDS


def test_settings_ignore_runtime_timeout_overrides() -> None:
    settings = Settings(
        credentials_cipher_backend="insecure",
        temporal_address="localhost:7233",
        temporal_namespace="default",
        session_idle_timeout_seconds=12,
        sandbox_timeout_seconds=90,
        source_snapshot_store_backend="memory",
    )

    assert settings.session_idle_timeout_seconds == DEFAULT_SESSION_IDLE_TIMEOUT_SECONDS
    assert settings.sandbox_timeout_seconds == DEFAULT_SANDBOX_TIMEOUT_SECONDS


def test_settings_require_explicit_source_store_without_bucket() -> None:
    with pytest.raises(
        ValidationError,
        match=(
            "SOURCE_SNAPSHOT_STORE_BACKEND is required unless "
            "SOURCE_SNAPSHOT_BUCKET is set."
        ),
    ):
        Settings(
            credentials_cipher_backend="insecure",
            temporal_address="localhost:7233",
            temporal_namespace="default",
        )


def test_settings_allow_explicit_in_memory_source_store_for_tests() -> None:
    settings = Settings(
        credentials_cipher_backend="insecure",
        temporal_address="localhost:7233",
        temporal_namespace="default",
        source_snapshot_store_backend="memory",
    )

    assert settings.source_snapshot_store_backend == "memory"
    assert settings.source_snapshot_bucket is None


def test_settings_default_concurrency_caps_are_positive() -> None:
    settings = Settings(
        credentials_cipher_backend="insecure",
        temporal_address="localhost:7233",
        temporal_namespace="default",
        source_snapshot_store_backend="memory",
    )

    assert settings.max_concurrent_activities == 20
    assert settings.max_concurrent_workflow_tasks == 20


def test_settings_reject_non_positive_concurrency_caps() -> None:
    with pytest.raises(ValidationError):
        Settings(
            credentials_cipher_backend="insecure",
            temporal_address="localhost:7233",
            temporal_namespace="default",
            max_concurrent_activities=0,
            source_snapshot_store_backend="memory",
        )
    with pytest.raises(ValidationError):
        Settings(
            credentials_cipher_backend="insecure",
            temporal_address="localhost:7233",
            temporal_namespace="default",
            max_concurrent_workflow_tasks=-1,
            source_snapshot_store_backend="memory",
        )
