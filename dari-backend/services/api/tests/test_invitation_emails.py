from __future__ import annotations

import asyncio
from typing import Any

import pytest
from resend import exceptions as resend_exceptions

from agent_host.application import (
    OrganizationInvitationEmail,
    OrganizationInvitationEmailError,
)
from agent_host.domain import OrganizationRole
from app.invitation_emails import ResendOrganizationInvitationEmailSender


class _RecordingResendEmailsClient:
    def __init__(self) -> None:
        self.payloads: list[dict[str, Any]] = []

    async def send_async(self, payload: dict[str, Any]) -> dict[str, str]:
        self.payloads.append(payload)
        return {"id": "email_123"}


class _FailingResendEmailsClient:
    async def send_async(self, payload: dict[str, Any]) -> dict[str, str]:
        raise resend_exceptions.ValidationError(
            message="from domain is not verified",
            error_type="validation_error",
            code=422,
        )


def test_resend_invitation_sender_sends_org_invite_email() -> None:
    client = _RecordingResendEmailsClient()
    sender = ResendOrganizationInvitationEmailSender(
        api_key="resend-secret",
        from_email="Dari <noreply@dari.dev>",
        app_url="https://app.example.com/",
        emails_client=client,
    )

    asyncio.run(sender.send_organization_invitation(_invitation()))

    assert len(client.payloads) == 1
    payload = client.payloads[0]
    assert payload["from"] == "Dari <noreply@dari.dev>"
    assert payload["to"] == ["teammate@example.test"]
    assert payload["subject"] == "Owner invited you to join Acme"
    assert "Owner invited you to join <strong>Acme</strong>" in payload["html"]
    assert "Accept invitation" in payload["html"]
    assert "https://app.example.com/invitations/oinv_123/accept" in payload["html"]
    assert "Owner invited you to join Acme on Dari." in payload["text"]


def test_resend_invitation_sender_escapes_html_values() -> None:
    client = _RecordingResendEmailsClient()
    sender = ResendOrganizationInvitationEmailSender(
        api_key="resend-secret",
        from_email="Dari <noreply@dari.dev>",
        app_url="https://app.example.com/<bad>",
        emails_client=client,
    )

    asyncio.run(
        sender.send_organization_invitation(
            OrganizationInvitationEmail(
                invitation_id="oinv_123",
                email="teammate@example.test",
                role=OrganizationRole.MEMBER,
                organization_id="org_123",
                organization_name="<Acme>",
                organization_slug="acme",
                invited_by_user_id="usr_123",
                invited_by_email="owner@example.test",
                invited_by_display_name="<Owner>",
            )
        )
    )

    payload = client.payloads[0]
    assert (
        "&lt;Owner&gt; invited you to join <strong>&lt;Acme&gt;</strong>"
        in payload["html"]
    )
    assert (
        "https://app.example.com/&lt;bad&gt;/invitations/oinv_123/accept"
        in payload["html"]
    )


def test_resend_invitation_sender_surfaces_resend_error_message() -> None:
    sender = ResendOrganizationInvitationEmailSender(
        api_key="resend-secret",
        from_email="Dari <noreply@dari.dev>",
        app_url="https://app.example.com",
        emails_client=_FailingResendEmailsClient(),
    )

    with pytest.raises(OrganizationInvitationEmailError) as exc_info:
        asyncio.run(sender.send_organization_invitation(_invitation()))

    assert (
        str(exc_info.value)
        == "Resend invitation email failed: from domain is not verified"
    )


def _invitation() -> OrganizationInvitationEmail:
    return OrganizationInvitationEmail(
        invitation_id="oinv_123",
        email="teammate@example.test",
        role=OrganizationRole.MEMBER,
        organization_id="org_123",
        organization_name="Acme",
        organization_slug="acme",
        invited_by_user_id="usr_123",
        invited_by_email="owner@example.test",
        invited_by_display_name="Owner",
    )
