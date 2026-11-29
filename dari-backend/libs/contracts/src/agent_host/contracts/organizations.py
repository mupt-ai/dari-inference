"""Contracts for organization and API key management."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from agent_host.domain import OrganizationApiKeyKind, OrganizationRole

OrganizationApiKeyType = Literal["management", "routing"]
CreatableOrganizationApiKeyType = OrganizationApiKeyType


@dataclass(frozen=True, slots=True)
class BootstrapUserRequest:
    """Input used to bootstrap a logged-in Supabase user locally."""

    supabase_user_id: str
    email: str | None
    phone: str | None = None
    display_name: str | None = None


@dataclass(frozen=True, slots=True)
class OrganizationSummary:
    """One organization visible to a user."""

    id: str
    name: str
    slug: str
    role: OrganizationRole
    created_at: datetime
    is_personal: bool = False


@dataclass(frozen=True, slots=True)
class OrganizationMemberSummary:
    """One member of an organization."""

    user_id: str
    email: str | None
    phone: str | None
    display_name: str | None
    role: OrganizationRole
    created_at: datetime
    is_personal_owner: bool = False


@dataclass(frozen=True, slots=True)
class OrganizationInvitationSummary:
    """One organization invitation."""

    id: str
    email: str
    role: OrganizationRole
    created_at: datetime
    accepted_at: datetime | None = None
    revoked_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class OrganizationApiKeySummary:
    """Non-secret metadata for an organization API key."""

    id: str
    label: str
    key_prefix: str
    key_kind: OrganizationApiKeyKind
    key_type: OrganizationApiKeyType
    created_by_user_id: str
    created_for_user_id: str | None
    attributed_to_user_id: str | None
    device_name: str | None
    created_at: datetime
    last_used_at: datetime | None = None
    expires_at: datetime | None = None
    revoked_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class BootstrapUserResponse:
    """User profile plus current memberships after bootstrap."""

    user_id: str
    email: str | None
    phone: str | None
    display_name: str | None
    organizations: tuple[OrganizationSummary, ...]
    is_admin: bool = False


@dataclass(frozen=True, slots=True)
class CreateOrganizationRequest:
    """Create a new organization for the current user."""

    name: str


@dataclass(frozen=True, slots=True)
class UpdateOrganizationRequest:
    """Update an organization's user-facing properties."""

    name: str


@dataclass(frozen=True, slots=True)
class InviteOrganizationMemberRequest:
    """Invite a user to an organization by email."""

    email: str
    role: OrganizationRole


@dataclass(frozen=True, slots=True)
class UpdateOrganizationMemberRoleRequest:
    """Change one active membership from an expected role to a new role."""

    role: OrganizationRole
    expected_role: OrganizationRole


@dataclass(frozen=True, slots=True)
class CreateOrganizationApiKeyRequest:
    """Create a new manual organization API key."""

    label: str
    key_type: CreatableOrganizationApiKeyType = "management"
    expires_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class SetOrganizationApiKeyAttributionRequest:
    """Assign or clear the current administrative owner of an API key."""

    user_id: str | None


@dataclass(frozen=True, slots=True)
class EnsureManagedCliApiKeyRequest:
    """Ensure a per-user managed CLI API key exists for one org."""

    device_name: str | None = None


@dataclass(frozen=True, slots=True)
class IssuedOrganizationApiKey:
    """Secret-bearing API key issuance result."""

    api_key: str
    metadata: OrganizationApiKeySummary
