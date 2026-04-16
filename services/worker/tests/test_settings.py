from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.settings import Settings


def test_settings_require_temporal_address_and_namespace() -> None:
    with pytest.raises(ValidationError):
        Settings(
            deploy_environment="dev",
            credentials_cipher_backend="insecure",
            temporal_namespace="default",
        )

    with pytest.raises(ValidationError):
        Settings(
            deploy_environment="dev",
            credentials_cipher_backend="insecure",
            temporal_address="localhost:7233",
        )


def test_settings_default_temporal_task_queue_is_generic() -> None:
    settings = Settings(
        deploy_environment="dev",
        credentials_cipher_backend="insecure",
        temporal_address="localhost:7233",
        temporal_namespace="default",
    )

    assert settings.temporal_task_queue == "dari-sessions"
    assert settings.pi_kernel_temporal_task_queue == "dari-pi-kernel"


def test_settings_honor_idle_timeout_override() -> None:
    settings = Settings(
        deploy_environment="dev",
        credentials_cipher_backend="insecure",
        temporal_address="localhost:7233",
        temporal_namespace="default",
        session_idle_timeout_seconds=12,
    )

    assert settings.session_idle_timeout_seconds == 12


def test_settings_default_source_store_is_in_memory_without_bucket() -> None:
    settings = Settings(
        deploy_environment="dev",
        credentials_cipher_backend="insecure",
        temporal_address="localhost:7233",
        temporal_namespace="default",
    )

    assert settings.source_snapshot_store_backend == "memory"
    assert settings.source_snapshot_bucket is None


def test_settings_honor_sandbox_timeout_override() -> None:
    settings = Settings(
        deploy_environment="dev",
        credentials_cipher_backend="insecure",
        temporal_address="localhost:7233",
        temporal_namespace="default",
        sandbox_timeout_seconds=90,
    )

    assert settings.sandbox_timeout_seconds == 90
