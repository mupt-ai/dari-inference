"""Contracts for organization credential management."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True, slots=True)
class OrganizationCredentialSummary:
    """Non-secret metadata for one organization credential."""

    id: str
    name: str
    created_by_user_id: str
    updated_by_user_id: str
    created_at: datetime
    updated_at: datetime
    last_used_at: datetime | None = None
    deleted_at: datetime | None = None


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
class UpsertOrganizationCredentialResult:
    """Result returned after storing one organization credential."""

    credential: OrganizationCredentialSummary
    created: bool
