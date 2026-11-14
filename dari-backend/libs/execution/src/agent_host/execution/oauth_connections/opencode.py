"""OpenCode Go subscription connection.

The OpenCode Console device sign-in that `opencode auth login` runs: the user
approves a code in the console, choosing the workspace with the Go plan, and
the token it issues is scoped to that workspace and serves Go inference.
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
from .http import get_json, post_json
from .tokens import positive_int, required_string


CONSOLE_URL = "https://opencode.ai/console"
CLIENT_ID = "opencode-cli"
DEVICE_CODE_URL = f"{CONSOLE_URL}/auth/device/code"
TOKEN_URL = f"{CONSOLE_URL}/auth/device/token"
USER_URL = f"{CONSOLE_URL}/api/user"
DEVICE_CODE_GRANT = "urn:ietf:params:oauth:grant-type:device_code"
FLOW_TIMEOUT = timedelta(minutes=10)
PENDING_CODES = ("authorization_pending", "slow_down")


class OpenCodeGoConnection:
    """Sign in to the OpenCode Console workspace that holds a Go plan."""

    provider = SubscriptionOAuthProvider.OPENCODE_GO

    async def start(self) -> SubscriptionOAuthAuthorization:
        device = await post_json(
            DEVICE_CODE_URL,
            {"client_id": CLIENT_ID, "supports_org_scope": True},
            operation="OpenCode device code request",
        )
        verification = required_string(device, "verification_uri_complete")
        return SubscriptionOAuthAuthorization(
            authorization_url=(
                f"https://opencode.ai{verification}"
                if verification.startswith("/")
                else verification
            ),
            expires_at=datetime.now(tz=UTC) + FLOW_TIMEOUT,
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
            token = await post_json(
                TOKEN_URL,
                {
                    "grant_type": DEVICE_CODE_GRANT,
                    "device_code": required_string(flow_payload, "device_code"),
                    "client_id": CLIENT_ID,
                },
                operation="OpenCode device approval check",
            )
        except SubscriptionOAuthProviderError as exc:
            _raise_pending(exc.error_code)
            raise
        if "access_token" not in token:
            _raise_pending(token.get("error"))
            raise SubscriptionOAuthProviderError(
                "OpenCode returned an incomplete device token response."
            )
        return await _credential(token)

    async def refresh(
        self,
        credential: SubscriptionOAuthCredential,
    ) -> SubscriptionOAuthCredential:
        token = await post_json(
            TOKEN_URL,
            {
                "grant_type": "refresh_token",
                "refresh_token": credential.refresh_token,
                "client_id": CLIENT_ID,
            },
            operation="OpenCode sign-in refresh",
        )
        return await _credential(token, workspace=credential.account_id)


def _raise_pending(error_code: object) -> None:
    if error_code in PENDING_CODES:
        raise ValueError(
            "OpenCode approval is still pending. Enter the code in the OpenCode "
            "console, finish approval, then try again."
        )
    if error_code == "access_denied":
        raise ValueError("The sign-in was declined on OpenCode. Start again to retry.")
    if error_code == "expired_token":
        raise ValueError("The OpenCode sign-in code expired. Start again.")


async def _credential(
    token: dict[str, Any], *, workspace: str | None = None
) -> SubscriptionOAuthCredential:
    access_token = required_string(token, "access_token")
    org_id = token.get("org_id")
    return SubscriptionOAuthCredential(
        provider=SubscriptionOAuthProvider.OPENCODE_GO,
        access_token=access_token,
        refresh_token=required_string(token, "refresh_token"),
        expires_at=datetime.now(tz=UTC)
        + timedelta(seconds=positive_int(token.get("expires_in"), default=3600)),
        # The workspace the sign-in chose, which holds the Go plan.
        account_id=org_id if isinstance(org_id, str) and org_id else workspace,
        account_email=await _email(access_token),
    )


async def _email(access_token: str) -> str | None:
    """The signed-in member's email, shown with the subscription."""
    try:
        user = await get_json(
            USER_URL,
            operation="OpenCode user lookup",
            headers={"Authorization": f"Bearer {access_token}"},
        )
    except SubscriptionOAuthProviderError:
        return None
    email = user.get("email")
    return email if isinstance(email, str) and email else None
