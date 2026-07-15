"""HTTP transport schemas for organization credential routes."""

from __future__ import annotations

from datetime import datetime
from pydantic import BaseModel, ConfigDict, Field

from .credentials import CredentialKind, CredentialScope, SubscriptionOAuthProvider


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
    credential_kind: CredentialKind
    credential_scope: CredentialScope
    owner_user_id: str | None
    oauth_provider: SubscriptionOAuthProvider | None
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


class StartSubscriptionOAuthPayload(BaseModel):
    """Start a provider subscription authorization flow."""

    model_config = ConfigDict(extra="forbid")

    provider: SubscriptionOAuthProvider


class StartSubscriptionOAuthResponseBody(BaseModel):
    """Browser instructions for a subscription authorization flow."""

    provider: SubscriptionOAuthProvider
    session_token: str
    authorization_url: str
    expires_at: datetime


class CompleteSubscriptionOAuthPayload(BaseModel):
    """Finish a provider subscription authorization flow."""

    model_config = ConfigDict(extra="forbid")

    session_token: str = Field(min_length=1)
    authorization_response: str = Field(min_length=1)
