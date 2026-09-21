"""Contracts for organization credential management."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any, Literal


CredentialKind = Literal["secret", "oauth"]
CredentialScope = Literal["organization", "user"]
CredentialAuthScheme = Literal[
    "api_key", "aws_sigv4", "aws_assume_role", "azure_api_key", "oauth"
]


class SubscriptionOAuthProvider(StrEnum):
    """Subscription provider supported by the credential OAuth flow."""

    OPENAI_CODEX = "openai_codex"
    ANTHROPIC_CLAUDE_CODE = "anthropic_claude_code"


@dataclass(frozen=True, slots=True)
class OrganizationCredentialSummary:
    """Non-secret metadata for one organization credential."""

    id: str
    name: str
    label: str | None
    provider: str | None
    auth_scheme: CredentialAuthScheme | None
    safe_metadata: dict[str, Any]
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
    unavailable_until: datetime | None = None
    unavailable_reason: str | None = None
    deleted_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class ResolvedOrganizationCredential:
    """A decrypted credential resolved for runtime use."""

    name: str
    value: str
    provider: str | None = None
    auth_scheme: CredentialAuthScheme | None = None
    credential_kind: CredentialKind = "secret"
    credential_scope: CredentialScope = "organization"
    owner_user_id: str | None = None
    oauth_provider: SubscriptionOAuthProvider | None = None
    unavailable_until: datetime | None = None


@dataclass(frozen=True, slots=True)
class CreateOrganizationCredentialRequest:
    """Create one organization credential value."""

    name: str
    value: str


@dataclass(frozen=True, slots=True)
class UpsertOrganizationCredentialRequest:
    """Create or replace one organization credential value."""

    name: str
    value: str


@dataclass(frozen=True, slots=True)
class CreateProviderCredentialRequest:
    """Create one typed provider credential."""

    label: str
    provider: str
    auth_scheme: CredentialAuthScheme
    value: str


@dataclass(frozen=True, slots=True)
class UpdateProviderCredentialRequest:
    """Update one typed provider credential."""

    label: str
    auth_scheme: CredentialAuthScheme | None = None
    value: str | None = None
    region: str | None = None
    endpoint: str | None = None


@dataclass(frozen=True, slots=True)
class UpsertOrganizationCredentialResult:
    """Result returned after storing one organization credential."""

    credential: OrganizationCredentialSummary
    created: bool


@dataclass(frozen=True, slots=True)
class SubscriptionOAuthCredential:
    """Encrypted-at-rest OAuth material returned by a subscription provider."""

    provider: SubscriptionOAuthProvider
    access_token: str
    refresh_token: str
    expires_at: datetime
    account_id: str | None = None


@dataclass(frozen=True, slots=True)
class SubscriptionOAuthAuthorization:
    """Provider authorization instructions plus server-private flow state."""

    authorization_url: str
    expires_at: datetime
    flow_payload: dict[str, Any]
    user_code: str | None = None


@dataclass(frozen=True, slots=True)
class SubscriptionOAuthStart:
    """One browser authorization flow."""

    provider: SubscriptionOAuthProvider
    session_token: str
    authorization_url: str
    expires_at: datetime
    user_code: str | None = None
