"""Contracts for organization storage binding management."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from agent_host.domain import (
    StorageBindingProvider,
    normalize_storage_base_prefix,
    normalize_storage_binding_name,
)

from .environment_variables import (
    normalize_environment_variable_name as _normalize_environment_variable_name,
)


@dataclass(frozen=True, slots=True)
class CreateStorageBindingRequest:
    """Create one immutable organization storage binding."""

    provider: StorageBindingProvider
    name: str
    bucket: str
    base_prefix: str
    service_account_key_credential_name: str

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "name",
            normalize_storage_binding_name(self.name, label="Storage binding name"),
        )
        normalized_bucket = self.bucket.strip()
        if not normalized_bucket:
            raise ValueError("Storage binding bucket must be non-empty.")
        object.__setattr__(self, "bucket", normalized_bucket)
        object.__setattr__(
            self,
            "base_prefix",
            normalize_storage_base_prefix(self.base_prefix),
        )
        object.__setattr__(
            self,
            "service_account_key_credential_name",
            _normalize_environment_variable_name(
                self.service_account_key_credential_name,
                non_string_error=(
                    "Storage binding service_account_key_credential_name must match "
                    "^[A-Z_][A-Z0-9_]*$."
                ),
                empty_error=(
                    "Storage binding service_account_key_credential_name must be non-empty."
                ),
                invalid_error=(
                    "Storage binding service_account_key_credential_name must match "
                    "^[A-Z_][A-Z0-9_]*$."
                ),
            ),
        )
        if self.provider is not StorageBindingProvider.GCS:
            raise ValueError(
                f"Storage binding provider {self.provider.value!r} is not supported yet."
            )


@dataclass(frozen=True, slots=True)
class StorageBindingSummary:
    """Non-secret organization storage binding metadata."""

    id: str
    name: str
    provider: StorageBindingProvider
    bucket: str
    base_prefix: str
    service_account_key_credential_name: str
    created_by_user_id: str
    updated_by_user_id: str
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None
