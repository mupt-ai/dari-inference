"""Invitation email application ports and DTOs."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from agent_host.domain import OrganizationRole


@dataclass(frozen=True, slots=True)
class OrganizationInvitationEmail:
    """Email notification context for one organization invitation."""

    invitation_id: str
    email: str
    role: OrganizationRole
    organization_id: str
    organization_name: str
    organization_slug: str
    invited_by_user_id: str
    invited_by_email: str
    invited_by_display_name: str | None


class OrganizationInvitationEmailSender(Protocol):
    """Sends user-facing organization invitation emails."""

    async def send_organization_invitation(
        self,
        invitation: OrganizationInvitationEmail,
    ) -> None:
        """Send an invitation email or raise OrganizationInvitationEmailError."""
