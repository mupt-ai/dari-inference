"""HTTP transport schemas for organization credential routes."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .credentials import (
    CredentialAuthScheme,
    CredentialKind,
    CredentialScope,
    SubscriptionOAuthProvider,
)


class CreateOrganizationCredentialPayload(BaseModel):
    """Create credential request payload."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1)
    value: str = Field(min_length=1)


class UpsertOrganizationCredentialPayload(BaseModel):
    """Create-or-update credential request payload."""

    model_config = ConfigDict(extra="forbid")

    value: str = Field(min_length=1)


class ApiKeyProviderCredentialBody(BaseModel):
    """Plaintext API key accepted only on typed credential writes."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["api_key"]
    api_key: str = Field(min_length=1)


class AwsSigV4ProviderCredentialBody(BaseModel):
    """Plaintext AWS IAM material accepted only on typed credential writes."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["aws_sigv4"]
    access_key_id: str = Field(min_length=1)
    secret_access_key: str = Field(min_length=1)
    session_token: str | None = None
    region: str = Field(pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)+-[0-9]+$")


ProviderCredentialBody = Annotated[
    ApiKeyProviderCredentialBody | AwsSigV4ProviderCredentialBody,
    Field(discriminator="type"),
]


class CreateProviderCredentialPayload(BaseModel):
    """Create one typed provider credential."""

    model_config = ConfigDict(extra="forbid")

    label: str = Field(min_length=1, max_length=120)
    provider: str = Field(min_length=1, max_length=120)
    auth: ProviderCredentialBody


class UpdateProviderCredentialPayload(BaseModel):
    """Update metadata or replace the secret for one provider credential."""

    model_config = ConfigDict(extra="forbid")

    label: str = Field(min_length=1, max_length=120)
    auth: ProviderCredentialBody | None = None
    region: str | None = Field(
        default=None,
        pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)+-[0-9]+$",
    )

    @model_validator(mode="after")
    def reject_ambiguous_region(self) -> UpdateProviderCredentialPayload:
        if self.auth is not None and self.region is not None:
            raise ValueError("region cannot be combined with auth")
        return self


class OrganizationCredentialResponseBody(BaseModel):
    """Non-secret organization credential metadata."""

    id: str
    name: str
    label: str | None
    provider: str | None
    auth_scheme: CredentialAuthScheme | None
    safe_metadata: dict[str, str]
    payload_version: int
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
    # False until the organization is on the Pro plan or an admin enabled them;
    # connected subscriptions stay saved but routers use their own credentials.
    personal_subscriptions_allowed: bool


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
