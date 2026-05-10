"""HTTP transport schemas for organization storage binding routes."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from agent_host.domain import StorageBindingProvider


class CreateStorageBindingPayload(BaseModel):
    """Create-storage-binding request payload."""

    model_config = ConfigDict(extra="forbid")

    provider: StorageBindingProvider
    name: str = Field(min_length=1)
    bucket: str = Field(min_length=1)
    base_prefix: str = Field(min_length=1)
    service_account_key_credential_name: str = Field(min_length=1)


class StorageBindingResponseBody(BaseModel):
    """Storage binding response payload."""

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


class StorageBindingsResponseBody(BaseModel):
    """Storage binding list response payload."""

    storage_bindings: list[StorageBindingResponseBody]
