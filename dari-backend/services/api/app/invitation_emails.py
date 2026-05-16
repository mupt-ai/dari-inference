"""Organization invitation email delivery."""

from __future__ import annotations

from html import escape
from typing import Any, Protocol

import resend
from resend import exceptions as resend_exceptions

from agent_host.application import (
    OrganizationInvitationEmail,
    OrganizationInvitationEmailError,
    OrganizationInvitationEmailSender,
)
from app.settings import Settings


class ResendEmailsClient(Protocol):
    """Subset of the Resend SDK used by invitation email delivery."""

    async def send_async(self, payload: dict[str, Any]) -> Any:
        """Send one email payload."""


class ResendSdkEmailsClient:
    """Thin adapter around the Resend Python SDK."""

    async def send_async(self, payload: dict[str, Any]) -> Any:
        return await resend.Emails.send_async(payload)


class UnconfiguredOrganizationInvitationEmailSender:
    """Reject invitations when email delivery is not configured."""

    async def send_organization_invitation(
        self,
        invitation: OrganizationInvitationEmail,
    ) -> None:
        raise OrganizationInvitationEmailError(
            "Organization invitation emails are not configured."
        )


class ResendOrganizationInvitationEmailSender:
    """Send organization invite notifications through Resend."""

    def __init__(
        self,
        *,
        api_key: str,
        from_email: str,
        app_url: str,
        emails_client: ResendEmailsClient | None = None,
    ) -> None:
        self._api_key = api_key
        self._from_email = from_email
        self._app_url = app_url.rstrip("/")
        self._emails_client = emails_client or ResendSdkEmailsClient()

    async def send_organization_invitation(
        self,
        invitation: OrganizationInvitationEmail,
    ) -> None:
        previous_api_key = resend.api_key
        resend.api_key = self._api_key
        try:
            await self._emails_client.send_async(
                _build_resend_payload(invitation, self)
            )
        except resend_exceptions.ResendError as exc:
            raise _build_resend_error(exc) from exc
        except Exception as exc:
            raise OrganizationInvitationEmailError(
                "Resend invitation email request failed."
            ) from exc
        finally:
            resend.api_key = previous_api_key

    @property
    def from_email(self) -> str:
        return self._from_email

    @property
    def app_url(self) -> str:
        return self._app_url


def build_organization_invitation_email_sender(
    settings: Settings,
) -> OrganizationInvitationEmailSender:
    """Build the configured invitation email sender for this API process."""
    if settings.resend_invitation_email_configured:
        if settings.resend_api_key is None:
            raise RuntimeError("RESEND_API_KEY is required for invitation emails.")
        if settings.web_app_url is None:
            raise RuntimeError("DARI_WEB_APP_URL is required for invitation emails.")
        return ResendOrganizationInvitationEmailSender(
            api_key=settings.resend_api_key,
            from_email=settings.invitation_email_from,
            app_url=settings.web_app_url,
        )
    return UnconfiguredOrganizationInvitationEmailSender()


def _build_resend_payload(
    invitation: OrganizationInvitationEmail,
    sender: ResendOrganizationInvitationEmailSender,
) -> dict[str, Any]:
    inviter_name = invitation.invited_by_display_name or invitation.invited_by_email
    subject = f"{inviter_name} invited you to join {invitation.organization_name}"
    accept_url = f"{sender.app_url}/invitations/{invitation.invitation_id}/accept"
    return {
        "from": sender.from_email,
        "to": [invitation.email],
        "subject": subject,
        "html": _build_html_body(invitation, accept_url),
        "text": _build_text_body(invitation, accept_url),
    }


def _build_text_body(invitation: OrganizationInvitationEmail, accept_url: str) -> str:
    inviter_name = invitation.invited_by_display_name or invitation.invited_by_email
    return "\n".join(
        [
            f"{inviter_name} invited you to join {invitation.organization_name} on Dari.",
            "",
            f"You'll join as a {invitation.role.value}.",
            "",
            "Open this link and sign in with this email address to accept the invitation:",
            accept_url,
            "",
            "If you weren't expecting this invitation, you can ignore this email.",
        ]
    )


def _build_html_body(invitation: OrganizationInvitationEmail, accept_url: str) -> str:
    inviter_name = invitation.invited_by_display_name or invitation.invited_by_email
    escaped_inviter_name = escape(inviter_name)
    escaped_org_name = escape(invitation.organization_name)
    escaped_role = escape(invitation.role.value)
    escaped_accept_url = escape(accept_url, quote=True)
    return f"""
<table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="margin:0;padding:0;background:#f6f7f9;">
  <tr>
    <td align="center" style="padding:32px 16px;">
      <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="max-width:560px;background:#ffffff;border:1px solid #e5e7eb;border-radius:12px;">
        <tr>
          <td style="padding:32px;font-family:Arial,Helvetica,sans-serif;color:#111827;">
            <div style="font-size:14px;font-weight:700;letter-spacing:0.08em;text-transform:uppercase;color:#6b7280;margin-bottom:20px;">Dari</div>
            <h1 style="margin:0 0 16px;font-size:24px;line-height:1.3;font-weight:700;color:#111827;">You’ve been invited to an organization</h1>
            <p style="margin:0 0 20px;font-size:16px;line-height:1.6;color:#374151;">
              {escaped_inviter_name} invited you to join <strong>{escaped_org_name}</strong> on Dari.
            </p>
            <p style="margin:0 0 28px;font-size:14px;line-height:1.6;color:#6b7280;">
              You’ll join as a <strong>{escaped_role}</strong>. Open this link and sign in with this email address to accept the invitation.
            </p>
            <table role="presentation" cellspacing="0" cellpadding="0" style="margin:0 0 28px;">
              <tr>
                <td bgcolor="#111827" style="border-radius:8px;">
                  <a href="{escaped_accept_url}" style="display:inline-block;padding:12px 18px;font-family:Arial,Helvetica,sans-serif;font-size:15px;font-weight:700;color:#ffffff;text-decoration:none;border-radius:8px;">Accept invitation</a>
                </td>
              </tr>
            </table>
            <p style="margin:0 0 8px;font-size:12px;line-height:1.5;color:#6b7280;">If the button doesn’t work, copy and paste this link into your browser:</p>
            <p style="margin:0;font-size:12px;line-height:1.5;color:#6b7280;word-break:break-all;"><a href="{escaped_accept_url}" style="color:#2563eb;text-decoration:underline;">{escaped_accept_url}</a></p>
          </td>
        </tr>
      </table>
    </td>
  </tr>
</table>
""".strip()


def _build_resend_error(
    exc: resend_exceptions.ResendError,
) -> OrganizationInvitationEmailError:
    message = exc.message.strip() if exc.message else "request failed"
    return OrganizationInvitationEmailError(
        f"Resend invitation email failed: {message}"
    )
