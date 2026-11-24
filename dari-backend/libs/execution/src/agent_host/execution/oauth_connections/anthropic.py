"""Anthropic Claude Code subscription OAuth connection."""

from __future__ import annotations

import logging
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlencode

from agent_host.contracts import (
    SubscriptionOAuthAuthorization,
    SubscriptionOAuthCredential,
    SubscriptionOAuthProvider,
)

from ..subscription_oauth import SubscriptionOAuthProviderError
from .authorization import (
    generate_pkce_pair,
    parse_authorization_response,
    random_url_safe,
)
from .http import get_json, post_json
from .tokens import positive_int, required_string


logger = logging.getLogger(__name__)

PROFILE_URL = "https://api.anthropic.com/api/oauth/profile"

CLIENT_ID = "9d1c250a-e61b-44d9-88ed-5944d1962f5e"
AUTHORIZE_URL = "https://claude.com/cai/oauth/authorize"
TOKEN_URL = "https://platform.claude.com/v1/oauth/token"
# Anthropic shows `code#state` on its own callback page for the user to paste back.
REDIRECT_URI = "https://platform.claude.com/oauth/code/callback"
CLAUDE_CODE_SCOPES = (
    "user:profile user:inference user:sessions:claude_code "
    "user:mcp_servers user:file_upload"
)
FLOW_TIMEOUT = timedelta(minutes=15)


class AnthropicClaudeCodeOAuthConnection:
    """Run the Anthropic OAuth protocol used by Claude Code subscriptions."""

    provider = SubscriptionOAuthProvider.ANTHROPIC_CLAUDE_CODE

    async def start(self) -> SubscriptionOAuthAuthorization:
        verifier, challenge = generate_pkce_pair()
        # The pasted `code#state` is shown to the user, so state must not be the verifier.
        state = random_url_safe(32)
        query = urlencode(
            {
                "code": "true",
                "client_id": CLIENT_ID,
                "response_type": "code",
                "redirect_uri": REDIRECT_URI,
                "scope": CLAUDE_CODE_SCOPES,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "state": state,
            }
        )
        return SubscriptionOAuthAuthorization(
            authorization_url=f"{AUTHORIZE_URL}?{query}",
            expires_at=datetime.now(tz=UTC) + FLOW_TIMEOUT,
            flow_payload={"code_verifier": verifier, "state": state},
        )

    async def complete(
        self,
        *,
        flow_payload: dict[str, Any],
        authorization_response: str,
    ) -> SubscriptionOAuthCredential:
        verifier = required_string(flow_payload, "code_verifier")
        expected_state = required_string(flow_payload, "state")
        if not authorization_response.strip():
            raise ValueError("Anthropic authorization code is required.")
        code, returned_state = parse_authorization_response(authorization_response)
        if returned_state is not None and returned_state != expected_state:
            raise ValueError(
                "Anthropic authorization state does not match. Start again."
            )
        token = await post_json(
            TOKEN_URL,
            {
                "grant_type": "authorization_code",
                "client_id": CLIENT_ID,
                "code": code,
                "state": returned_state or expected_state,
                "redirect_uri": REDIRECT_URI,
                "code_verifier": verifier,
            },
            operation="Anthropic subscription token exchange",
        )
        return await with_profile_plan(credential_from_token(token))

    async def refresh(
        self,
        credential: SubscriptionOAuthCredential,
    ) -> SubscriptionOAuthCredential:
        token = await post_json(
            TOKEN_URL,
            {
                "grant_type": "refresh_token",
                "client_id": CLIENT_ID,
                "refresh_token": credential.refresh_token,
                "scope": CLAUDE_CODE_SCOPES,
            },
            operation="Anthropic subscription token refresh",
        )
        return await with_profile_plan(
            credential_from_token(
                token,
                fallback_refresh_token=credential.refresh_token,
            )
        )


async def with_profile_plan(
    credential: SubscriptionOAuthCredential,
) -> SubscriptionOAuthCredential:
    # Claude Code reads the organization type from this profile, not the token.
    # Display metadata must not prevent saving an already-rotated refresh token.
    account = await profile_account(credential.access_token)
    if account is None:
        return credential
    return replace(
        credential,
        plan=account.get("plan"),
        workspace_id=account.get("workspace_id"),
        workspace_name=account.get("workspace_name"),
    )


async def profile_account(access_token: str) -> dict[str, str] | None:
    """The plan and organization Claude's profile names, as `safe_metadata`
    keys; None when the profile cannot be read."""
    try:
        profile = await get_json(
            PROFILE_URL,
            operation="Anthropic subscription profile lookup",
            headers={
                "Authorization": f"Bearer {access_token}",
                "anthropic-beta": "oauth-2025-04-20",
            },
        )
    except SubscriptionOAuthProviderError:
        logger.warning("Anthropic subscription profile unavailable; plan not updated.")
        return None
    organization = profile.get("organization")
    organization = organization if isinstance(organization, dict) else {}
    plans = {
        "claude_pro": "Pro",
        "claude_max": "Max",
        "claude_team": "Team",
        "claude_enterprise": "Enterprise",
    }
    organization_type = organization.get("organization_type")
    plan_type = plans.get(organization_type) if isinstance(organization_type, str) else None
    # Claude names some plans differently from their type: a claude_max
    # organization can be on Ultra.
    display = organization.get("plan_display_name")
    plan = display if isinstance(display, str) and display else plan_type
    workspace_id = organization.get("uuid")
    name = organization.get("name")
    account = {
        "plan": plan,
        "workspace_id": workspace_id if isinstance(workspace_id, str) else None,
        # A personal plan's organization is named for the email; say Personal.
        "workspace_name": (
            "Personal" if plan_type in ("Pro", "Max") else name if isinstance(name, str) else None
        ),
    }
    return {key: value for key, value in account.items() if value}


def credential_from_token(
    payload: dict[str, Any],
    *,
    fallback_refresh_token: str | None = None,
) -> SubscriptionOAuthCredential:
    access_token = required_string(payload, "access_token")
    refresh_token = payload.get("refresh_token")
    if not isinstance(refresh_token, str) or not refresh_token:
        refresh_token = fallback_refresh_token
    if not refresh_token:
        raise SubscriptionOAuthProviderError(
            "Subscription OAuth provider returned an incomplete response."
        )
    expires_in = positive_int(payload.get("expires_in"), default=None)
    account = payload.get("account")
    email = account.get("email_address") if isinstance(account, dict) else None
    return SubscriptionOAuthCredential(
        provider=SubscriptionOAuthProvider.ANTHROPIC_CLAUDE_CODE,
        access_token=access_token,
        refresh_token=refresh_token,
        expires_at=datetime.now(tz=UTC) + timedelta(seconds=expires_in),
        account_email=email if isinstance(email, str) and email else None,
    )
