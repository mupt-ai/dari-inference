"""Grok (SuperGrok or X Premium) subscription OAuth connection.

xAI's device sign-in for the Grok CLI. Its access token serves the xAI API
against the subscription instead of API credits.
"""

from __future__ import annotations

from dataclasses import replace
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
from .http import post_form
from .tokens import jwt_payload, positive_int, required_string


CLIENT_ID = "b1a00492-073a-47ea-816f-4c329264a828"
SCOPE = "openid profile email offline_access grok-cli:access api:access"
DEVICE_CODE_URL = "https://auth.x.ai/oauth2/device/code"
TOKEN_URL = "https://auth.x.ai/oauth2/token"


class XaiGrokOAuthConnection:
    """Sign in to a Grok subscription with xAI's device flow."""

    provider = SubscriptionOAuthProvider.XAI_GROK

    async def start(self) -> SubscriptionOAuthAuthorization:
        device = await post_form(
            DEVICE_CODE_URL,
            {"client_id": CLIENT_ID, "scope": SCOPE},
            operation="xAI device code request",
        )
        verification_url = device.get("verification_uri_complete")
        if not isinstance(verification_url, str) or not verification_url.startswith(
            "https://"
        ):
            verification_url = required_string(device, "verification_uri")
        return SubscriptionOAuthAuthorization(
            authorization_url=verification_url,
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
                TOKEN_URL,
                {
                    "grant_type": DEVICE_CODE_GRANT,
                    "client_id": CLIENT_ID,
                    "device_code": required_string(flow_payload, "device_code"),
                },
                operation="xAI device approval check",
            )
        except SubscriptionOAuthProviderError as exc:
            raise_for_device_approval(exc.error_code, provider="xAI")
            raise
        return _credential(token, refresh_token=required_string(token, "refresh_token"))

    async def refresh(
        self,
        credential: SubscriptionOAuthCredential,
    ) -> SubscriptionOAuthCredential:
        token = await post_form(
            TOKEN_URL,
            {
                "grant_type": "refresh_token",
                "client_id": CLIENT_ID,
                "refresh_token": credential.refresh_token,
            },
            operation="xAI sign-in refresh",
        )
        # xAI omits the refresh token when it does not rotate it.
        rotated = token.get("refresh_token")
        refreshed = _credential(
            token,
            refresh_token=(
                rotated
                if isinstance(rotated, str) and rotated
                else credential.refresh_token
            ),
        )
        # A refresh may carry no ID token; the signed-in account is unchanged.
        if refreshed.account_email is None:
            return replace(refreshed, account_email=credential.account_email)
        return refreshed


def _credential(
    token: dict[str, Any], *, refresh_token: str
) -> SubscriptionOAuthCredential:
    access_token = required_string(token, "access_token")
    return SubscriptionOAuthCredential(
        provider=SubscriptionOAuthProvider.XAI_GROK,
        access_token=access_token,
        refresh_token=refresh_token,
        expires_at=datetime.now(tz=UTC)
        + timedelta(seconds=positive_int(token.get("expires_in"), default=3600)),
        account_email=_email(token.get("id_token")),
    )


def _email(id_token: object) -> str | None:
    """The signed-in account's email from the OpenID token, when xAI sends it."""
    claims = jwt_payload(id_token) if isinstance(id_token, str) else None
    email = claims.get("email") if claims else None
    return email if isinstance(email, str) and email else None
