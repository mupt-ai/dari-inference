from __future__ import annotations

from decimal import Decimal

import pytest
from pydantic import ValidationError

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
    )

    assert settings.temporal_task_queue == "dari-sessions"
    assert settings.pi_kernel_temporal_task_queue == "dari-pi-kernel"


def test_settings_honor_idle_timeout_override() -> None:
    settings = Settings(
        credentials_cipher_backend="insecure",
        temporal_address="localhost:7233",
        temporal_namespace="default",
        session_idle_timeout_seconds=12,
    )

    assert settings.session_idle_timeout_seconds == 12


def test_settings_default_source_store_is_in_memory_without_bucket() -> None:
    settings = Settings(
        credentials_cipher_backend="insecure",
        temporal_address="localhost:7233",
        temporal_namespace="default",
    )

    assert settings.source_snapshot_store_backend == "memory"
    assert settings.source_snapshot_bucket is None


def test_settings_honor_sandbox_timeout_override() -> None:
    settings = Settings(
        credentials_cipher_backend="insecure",
        temporal_address="localhost:7233",
        temporal_namespace="default",
        sandbox_timeout_seconds=90,
    )

    assert settings.sandbox_timeout_seconds == 90


def test_settings_default_concurrency_caps_are_positive() -> None:
    settings = Settings(
        credentials_cipher_backend="insecure",
        temporal_address="localhost:7233",
        temporal_namespace="default",
    )

    assert settings.max_concurrent_activities == 20
    assert settings.max_concurrent_workflow_tasks == 20


def test_settings_parse_e2b_pricing_as_decimals() -> None:
    settings = Settings(
        credentials_cipher_backend="insecure",
        temporal_address="localhost:7233",
        temporal_namespace="default",
        dari_managed_e2b_vcpu_usd_per_second="0.000001",
        dari_managed_e2b_memory_gb_usd_per_second="0.000002",
    )

    assert settings.dari_managed_e2b_vcpu_usd_per_second == Decimal("0.000001")
    assert settings.dari_managed_e2b_memory_gb_usd_per_second == Decimal("0.000002")


def test_settings_reject_invalid_e2b_pricing() -> None:
    with pytest.raises(ValidationError):
        Settings(
            credentials_cipher_backend="insecure",
            temporal_address="localhost:7233",
            temporal_namespace="default",
            dari_managed_e2b_vcpu_usd_per_second="not-a-decimal",
        )
    with pytest.raises(ValidationError):
        Settings(
            credentials_cipher_backend="insecure",
            temporal_address="localhost:7233",
            temporal_namespace="default",
            dari_managed_e2b_memory_gb_usd_per_second="0",
        )


def test_settings_reject_non_positive_concurrency_caps() -> None:
    with pytest.raises(ValidationError):
        Settings(
            credentials_cipher_backend="insecure",
            temporal_address="localhost:7233",
            temporal_namespace="default",
            max_concurrent_activities=0,
        )
    with pytest.raises(ValidationError):
        Settings(
            credentials_cipher_backend="insecure",
            temporal_address="localhost:7233",
            temporal_namespace="default",
            max_concurrent_workflow_tasks=-1,
        )
