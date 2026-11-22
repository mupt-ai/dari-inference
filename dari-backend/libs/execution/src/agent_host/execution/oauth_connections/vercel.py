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
    SubscriptionUsage,
    SubscriptionUsageWindow,
)

from .http import get_json


# The team's Token Pass page, where a Token Pass key is created.
TOKEN_PASS_URL = "https://vercel.com/d?to=%2F%5Bteam%5D%2F%7E%2Fai-gateway%2Ftoken-pass"
FLOW_TIMEOUT = timedelta(minutes=15)
# The key carries no expiry; this only keeps the refresh path idle.
KEY_LIFETIME = timedelta(days=3650)
CREDITS_URL = "https://ai-gateway.vercel.sh/v1/credits"
# Each billing period grants $150 of Token Pass credit; the API reports only
# what remains, so usage is measured against the full grant.
TOKEN_PASS_CREDIT_USD = 150.0
MONTH_MINUTES = 30 * 24 * 60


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


async def read_token_pass_usage(
    access_token: str, account_id: str | None
) -> SubscriptionUsage | None:
    """How much of this period's Token Pass credit the team has spent."""
    credits = await get_json(
        CREDITS_URL,
        operation="Vercel Token Pass usage read",
        headers={"Authorization": f"Bearer {access_token}"},
        # The accounts view waits on this read.
        timeout=8,
    )
    return token_pass_usage_from_credits(credits, now=datetime.now(tz=UTC))


def token_pass_usage_from_credits(
    credits: dict[str, Any], *, now: datetime
) -> SubscriptionUsage | None:
    """`{token_pass: {remaining, resets_at} | null}`, remaining in USD as a
    string, or null while Vercel cannot read the balance."""
    token_pass = credits.get("token_pass")
    if not isinstance(token_pass, dict):
        return None
    try:
        remaining = float(token_pass["remaining"])
        reset = datetime.fromisoformat(token_pass["resets_at"])
    except (KeyError, TypeError, ValueError):
        return None
    return SubscriptionUsage.from_windows(
        [
            SubscriptionUsageWindow(
                minutes=MONTH_MINUTES,
                utilization=max(0.0, min(1.0, 1 - remaining / TOKEN_PASS_CREDIT_USD)),
                resets_at=reset if reset.tzinfo else reset.replace(tzinfo=UTC),
            )
        ],
        now=now,
    )
