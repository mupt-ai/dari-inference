"""GitHub Copilot subscription OAuth connection.

The github.com device sign-in Copilot's editor extensions run. The GitHub
token it issues never expires and is stored as the refresh token; it buys
short-lived Copilot tokens, which are the access token the gateway sends.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from agent_host.contracts import (
    SubscriptionOAuthAuthorization,
    SubscriptionOAuthCredential,
    SubscriptionOAuthProvider,
)

from ..subscription_oauth import SubscriptionOAuthProviderError
from .device_code import (
    DEVICE_CODE_GRANT,
    device_code_expires_at,
    raise_for_device_approval,
)
from .http import get_json, post_form
from .tokens import positive_int, required_string


# Copilot Chat's public OAuth app.
CLIENT_ID = "Iv1.b507a08c87ecfe98"
DEVICE_CODE_URL = "https://github.com/login/device/code"
ACCESS_TOKEN_URL = "https://github.com/login/oauth/access_token"
COPILOT_TOKEN_URL = "https://api.github.com/copilot_internal/v2/token"
USER_URL = "https://api.github.com/user"
# Copilot serves only clients that identify as its editor extension; the
# gateway sends the same headers with every Copilot request.
COPILOT_HEADERS = {
    "User-Agent": "GitHubCopilotChat/0.35.0",
    "Editor-Version": "vscode/1.107.0",
    "Editor-Plugin-Version": "copilot-chat/0.35.0",
    "Copilot-Integration-Id": "vscode-chat",
}
# Refresh before the Copilot token's own expiry so none dies mid-request.
EXPIRY_SKEW = timedelta(minutes=5)


class GitHubCopilotOAuthConnection:
    """Sign in to GitHub and exchange the token for Copilot tokens."""

    provider = SubscriptionOAuthProvider.GITHUB_COPILOT

    async def start(self) -> SubscriptionOAuthAuthorization:
        device = await post_form(
            DEVICE_CODE_URL,
            {"client_id": CLIENT_ID, "scope": "read:user"},
            operation="GitHub device code request",
            headers={"User-Agent": COPILOT_HEADERS["User-Agent"]},
        )
        return SubscriptionOAuthAuthorization(
            authorization_url=required_string(device, "verification_uri"),
            expires_at=device_code_expires_at(device),
            user_code=required_string(device, "user_code"),
            flow_payload={"device_code": required_string(device, "device_code")},
        )

    async def complete(
        self,
        *,
        flow_payload: dict[str, Any],
        authorization_response: str,
    ) -> SubscriptionOAuthCredential:
        try:
            token = await post_form(
                ACCESS_TOKEN_URL,
                {
                    "client_id": CLIENT_ID,
                    "device_code": required_string(flow_payload, "device_code"),
                    "grant_type": DEVICE_CODE_GRANT,
                },
                operation="GitHub device approval check",
                headers={"User-Agent": COPILOT_HEADERS["User-Agent"]},
            )
        except SubscriptionOAuthProviderError as exc:
            raise_for_device_approval(exc.error_code, provider="GitHub")
            raise
        # GitHub answers a pending approval with 200 and an `error` body.
        if "access_token" not in token:
            raise_for_device_approval(token.get("error"), provider="GitHub")
            raise SubscriptionOAuthProviderError(
                "GitHub returned an incomplete device token response."
            )
        github_token = required_string(token, "access_token")
        return await copilot_credential(
            github_token, account_email=await _account_name(github_token)
        )

    async def refresh(
        self,
        credential: SubscriptionOAuthCredential,
    ) -> SubscriptionOAuthCredential:
        return await copilot_credential(
            credential.refresh_token, account_email=credential.account_email
        )


async def copilot_credential(
    github_token: str, *, account_email: str | None = None
) -> SubscriptionOAuthCredential:
    """A fresh Copilot token bought with the account's GitHub token."""
    try:
        copilot = await get_json(
            COPILOT_TOKEN_URL,
            operation="GitHub Copilot token request",
            headers={"Authorization": f"Bearer {github_token}", **COPILOT_HEADERS},
        )
    except SubscriptionOAuthProviderError as exc:
        # GitHub refuses a Copilot token to an account without Copilot access
        # and says why.
        if exc.status in (401, 403, 404):
            reason = f" GitHub says: {exc.detail}" if exc.detail else ""
            raise SubscriptionOAuthProviderError(
                f"GitHub refused a Copilot token for this account.{reason}",
                status=exc.status,
                detail=exc.detail,
            ) from exc
        raise
    expires_at = datetime.fromtimestamp(
        positive_int(copilot.get("expires_at"), default=None), tz=UTC
    )
    return SubscriptionOAuthCredential(
        provider=SubscriptionOAuthProvider.GITHUB_COPILOT,
        access_token=required_string(copilot, "token"),
        refresh_token=github_token,
        expires_at=expires_at - EXPIRY_SKEW,
        account_email=account_email,
    )


async def _account_name(github_token: str) -> str | None:
    """The GitHub account's email, or its login when the email is private."""
    try:
        user = await get_json(
            USER_URL,
            operation="GitHub user lookup",
            headers={"Authorization": f"Bearer {github_token}"},
        )
    except SubscriptionOAuthProviderError:
        return None
    for field in ("email", "login"):
        value = user.get(field)
        if isinstance(value, str) and value:
            return value
    return None
