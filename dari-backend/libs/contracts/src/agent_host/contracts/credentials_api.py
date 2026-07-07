"""HTTP transport schemas for organization credential routes."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class CreateOrganizationCredentialPayload(BaseModel):
    """Create credential request payload."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1)
    value: str = Field(min_length=1)


class UpsertOrganizationCredentialPayload(BaseModel):
    """Create-or-update credential request payload."""

    model_config = ConfigDict(extra="forbid")

    value: str = Field(min_length=1)


class OrganizationCredentialResponseBody(BaseModel):
    """Non-secret organization credential metadata."""

    id: str
    name: str
    created_by_user_id: str
    updated_by_user_id: str
    created_at: datetime
    updated_at: datetime
    last_used_at: datetime | None = None
    deleted_at: datetime | None = None


class OrganizationCredentialsResponseBody(BaseModel):
    """Organization credential list response."""

    credentials: list[OrganizationCredentialResponseBody]


class UpsertOrganizationCredentialResponseBody(OrganizationCredentialResponseBody):
    """Upsert result for one organization credential."""

    created: bool
