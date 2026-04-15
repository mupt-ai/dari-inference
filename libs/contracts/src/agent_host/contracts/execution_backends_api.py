"""HTTP transport schemas for execution backend management routes."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from agent_host.domain import ExecutionBackendProvider, ExecutionBackendStatus


class CreateExecutionBackendPayload(BaseModel):
    """Create-execution-backend request payload."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1)
    provider: ExecutionBackendProvider
    config: dict[str, Any]


class E2BExecutionBackendConfigPayload(BaseModel):
    """HTTP payload shape for E2B execution backend config."""

    model_config = ConfigDict(extra="forbid")

    api_key_credential_name: str = Field(min_length=1)


class ExecutionBackendResponseBody(BaseModel):
    """Execution backend response payload."""

    id: str
    name: str
    provider: ExecutionBackendProvider
    status: ExecutionBackendStatus
    status_reason: str | None
    created_by_user_id: str
    updated_by_user_id: str
    created_at: datetime
    updated_at: datetime
    last_validated_at: datetime | None
    last_used_at: datetime | None
    deleted_at: datetime | None


class ExecutionBackendsResponseBody(BaseModel):
    """Execution backend list response payload."""

    execution_backends: list[ExecutionBackendResponseBody]
