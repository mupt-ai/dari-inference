"""Meta Muse Code subscription OAuth connection."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from agent_host.contracts import (
    SubscriptionOAuthAuthorization,
    SubscriptionOAuthCredential,
    SubscriptionOAuthProvider,
)

from ..subscription_oauth import SubscriptionOAuthProviderError
from .http import post_form, post_json
from .tokens import required_string


# Muse Code's own device sign-in (`muse login`), as its public launcher script
# runs it.
CLIENT_ID = "1031625952748946"
AUTH_BASE_URL = "https://auth.meta.com"
DEVICE_AUTHORIZATION_URL = f"{AUTH_BASE_URL}/oidc/device/authorization/"
TOKEN_URL = f"{AUTH_BASE_URL}/oidc/device/token/"
DEVICE_CODE_GRANT = "urn:ietf:params:oauth:grant-type:device_code"
# Muse Code mints its subscription's Model API key from the sign-in token here.
MINT_URL = "https://api.meta.ai/muse-code/key"
MINT_API_VERSION = "1.0.0"
FLOW_TIMEOUT = timedelta(minutes=15)
# Meta states no lifetime for a minted key, and Muse Code mints a fresh one at
# every start, so the key is minted again on this cadence.
MINTED_KEY_LIFETIME = timedelta(hours=12)
# Marks a stored sign-in refresh token, which is exchanged for a fresh sign-in
# token before each mint. Without it the stored value is the sign-in token.
SIGN_IN_REFRESH_PREFIX = "refresh:"


class MetaMuseOAuthConnection:
    """Sign in to a Muse Code subscription and mint its Model API key.

    The stored access token is the minted key the gateway sends to Meta. The
    refresh token is Meta's sign-in refresh token when Meta issues one, so the
    sign-in outlives its access token, and otherwise the sign-in token itself.
    """

    provider = SubscriptionOAuthProvider.META_MUSE

    async def start(self) -> SubscriptionOAuthAuthorization:
        payload = await post_form(
            DEVICE_AUTHORIZATION_URL,
            {"client_id": CLIENT_ID},
            operation="Meta device code request",
        )
        user_code = required_string(payload, "user_code")
        verification_url = payload.get("verification_uri_complete")
        if not isinstance(verification_url, str) or not verification_url.startswith(
            "https://"
        ):
            verification_url = required_string(payload, "verification_uri")
        return SubscriptionOAuthAuthorization(
            authorization_url=verification_url,
            expires_at=datetime.now(tz=UTC) + FLOW_TIMEOUT,
            user_code=user_code,
            flow_payload={"device_code": required_string(payload, "device_code")},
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
                    "device_code": required_string(flow_payload, "device_code"),
                    "client_id": CLIENT_ID,
                },
                operation="Meta device approval check",
            )
        except SubscriptionOAuthProviderError as exc:
            if exc.error_code in ("authorization_pending", "slow_down"):
                raise ValueError(
                    "Meta approval is still pending. Enter the code at Meta, "
                    "finish approval, then try again."
                ) from exc
            if exc.error_code == "access_denied":
                raise ValueError(
                    "The sign-in was declined on Meta. Start again to retry."
                ) from exc
            if exc.error_code == "expired_token":
                raise ValueError("The Meta sign-in code expired. Start again.") from exc
            raise
        return await mint_credential(
            required_string(token, "access_token"), stored_refresh_token(token)
        )

    async def refresh(
        self,
        credential: SubscriptionOAuthCredential,
    ) -> SubscriptionOAuthCredential:
        stored = credential.refresh_token
        if stored.startswith(SIGN_IN_REFRESH_PREFIX):
            token = await post_form(
                TOKEN_URL,
                {
                    "grant_type": "refresh_token",
                    "refresh_token": stored.removeprefix(SIGN_IN_REFRESH_PREFIX),
                    "client_id": CLIENT_ID,
                },
                operation="Meta sign-in refresh",
            )
            sign_in_token = required_string(token, "access_token")
            stored = stored_refresh_token(token) or stored
        else:
            sign_in_token = stored
        try:
            return await mint_credential(sign_in_token, stored)
        except ValueError as exc:
            # A lapsed plan fails routing like any other refresh failure.
            raise SubscriptionOAuthProviderError(str(exc)) from exc


def stored_refresh_token(token: dict[str, Any]) -> str | None:
    refresh_token = token.get("refresh_token")
    if isinstance(refresh_token, str) and refresh_token:
        return SIGN_IN_REFRESH_PREFIX + refresh_token
    return None


async def mint_credential(
    sign_in_token: str, refresh_token: str | None = None
) -> SubscriptionOAuthCredential:
    """Mint the subscription's Model API key from a Meta sign-in token."""
    minted = await post_json(
        MINT_URL,
        {},
        operation="Muse Code subscription key mint",
        headers={
            "Authorization": f"Bearer {sign_in_token}",
            "x-api-version": MINT_API_VERSION,
        },
    )
    # A key minted without an active plan bills Model API pay-as-you-go.
    if minted.get("is_subs_active") is not True:
        raise ValueError(
            "This Meta account has no active Muse Code subscription. "
            "Subscribe at https://accountscenter.meta.com/muse_code/, then connect again."
        )
    email = minted.get("user_email")
    return SubscriptionOAuthCredential(
        provider=SubscriptionOAuthProvider.META_MUSE,
        access_token=required_string(minted, "api_key"),
        refresh_token=refresh_token or sign_in_token,
        expires_at=datetime.now(tz=UTC) + MINTED_KEY_LIFETIME,
        account_email=email if isinstance(email, str) and email else None,
    )
