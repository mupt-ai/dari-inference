"""Vercel Token Pass subscription connection.

Token Pass has no sign-in protocol: its plan is an AI Gateway API key
restricted to Token Pass, which serves only the gateway's featured models and
never bills overage. The user creates the key in the Vercel dashboard and
pastes it back, and it never expires or refreshes.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from agent_host.contracts import (
    SubscriptionOAuthAuthorization,
    SubscriptionOAuthCredential,
    SubscriptionOAuthProvider,
)


# The team's Token Pass page, where a Token Pass key is created.
TOKEN_PASS_URL = "https://vercel.com/d?to=%2F%5Bteam%5D%2F%7E%2Fai-gateway%2Ftoken-pass"
FLOW_TIMEOUT = timedelta(minutes=15)
# The key carries no expiry; this only keeps the refresh path idle.
KEY_LIFETIME = timedelta(days=3650)


class VercelTokenPassConnection:
    """Connect a Vercel Token Pass by its pasted AI Gateway key."""

    provider = SubscriptionOAuthProvider.VERCEL_TOKEN_PASS

    async def start(self) -> SubscriptionOAuthAuthorization:
        return SubscriptionOAuthAuthorization(
            authorization_url=TOKEN_PASS_URL,
            expires_at=datetime.now(tz=UTC) + FLOW_TIMEOUT,
            flow_payload={},
        )

    async def complete(
        self,
        *,
        flow_payload: dict[str, Any],
        authorization_response: str,
    ) -> SubscriptionOAuthCredential:
        key = authorization_response.strip()
        if not key or any(character.isspace() for character in key):
            raise ValueError(
                "Paste a Token Pass API key from the Vercel dashboard, created "
                "with Restrict to Token Pass only."
            )
        return SubscriptionOAuthCredential(
            provider=SubscriptionOAuthProvider.VERCEL_TOKEN_PASS,
            access_token=key,
            refresh_token=key,
            expires_at=datetime.now(tz=UTC) + KEY_LIFETIME,
        )

    async def refresh(
        self,
        credential: SubscriptionOAuthCredential,
    ) -> SubscriptionOAuthCredential:
        return credential
