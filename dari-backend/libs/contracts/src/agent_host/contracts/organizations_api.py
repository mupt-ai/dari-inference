"""HTTP transport schemas for organization and API key management."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from agent_host.contracts.organizations import (
    CreatableOrganizationApiKeyType,
    OrganizationApiKeyType,
)
from agent_host.domain import (
    OrganizationApiKeyKind,
    OrganizationRole,
)


class CreateOrganizationPayload(BaseModel):
    """Create-organization request payload."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1)


class UpdateOrganizationPayload(BaseModel):
    """Update-organization request payload."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1)


class OrganizationResponseBody(BaseModel):
    """One organization visible to the current user."""

    id: str
    name: str
    slug: str
    role: OrganizationRole
    created_at: datetime
    is_personal: bool = False


class OrganizationsResponseBody(BaseModel):
    """Organization list response."""

    organizations: list[OrganizationResponseBody]


class BootstrapUserResponseBody(BaseModel):
    """Bootstrap response for a logged-in user."""

    user_id: str
    email: str | None = None
    phone: str | None = None
    display_name: str | None = None
    organizations: list[OrganizationResponseBody]
    is_admin: bool = False


class OrganizationMemberResponseBody(BaseModel):
    """One organization member."""

    user_id: str
    email: str | None = None
    phone: str | None = None
    display_name: str | None = None
    role: OrganizationRole
    created_at: datetime
    is_personal_owner: bool = False


class OrganizationMembersResponseBody(BaseModel):
    """Organization member list response."""

    members: list[OrganizationMemberResponseBody]


class UpdateOrganizationMemberRolePayload(BaseModel):
    """Change one active membership from an expected role to a new role."""

    model_config = ConfigDict(extra="forbid")

    role: OrganizationRole
    expected_role: OrganizationRole


class InviteOrganizationMemberPayload(BaseModel):
    """Invite-member request payload."""

    model_config = ConfigDict(extra="forbid")

    email: str = Field(min_length=3)
    role: OrganizationRole


class OrganizationInvitationResponseBody(BaseModel):
    """One organization invitation."""

    id: str
    email: str
    role: OrganizationRole
    created_at: datetime
    accepted_at: datetime | None = None
    revoked_at: datetime | None = None


class OrganizationApiKeyResponseBody(BaseModel):
    """Non-secret org API key metadata."""

    id: str
    label: str
    key_prefix: str
    key_kind: OrganizationApiKeyKind
    key_type: OrganizationApiKeyType
    created_by_user_id: str
    created_for_user_id: str | None = None
    attributed_to_user_id: str | None = None
    device_name: str | None = None
    created_at: datetime
    last_used_at: datetime | None = None
    expires_at: datetime | None = None
    revoked_at: datetime | None = None


class OrganizationApiKeysResponseBody(BaseModel):
    """Organization API key list response."""

    api_keys: list[OrganizationApiKeyResponseBody]


class CreateOrganizationApiKeyPayload(BaseModel):
    """Create-manual-key request payload.

    The public contract is key_type-only; legacy scope payloads are rejected.
    """

    model_config = ConfigDict(extra="forbid")

    label: str = Field(min_length=1)
    key_type: CreatableOrganizationApiKeyType = "management"
    expires_at: datetime | None = None


class SetOrganizationApiKeyAttributionPayload(BaseModel):
    """Assign or clear an API key's administrative attribution."""

    model_config = ConfigDict(extra="forbid")

    user_id: str | None = Field(min_length=1)


class IssuedOrganizationApiKeyResponseBody(OrganizationApiKeyResponseBody):
    """Secret-bearing API key issuance response."""

    api_key: str


class EnsureManagedCliApiKeyPayload(BaseModel):
    """Ensure-managed-key request payload."""

    model_config = ConfigDict(extra="forbid")

    device_name: str | None = Field(default=None, max_length=255)
