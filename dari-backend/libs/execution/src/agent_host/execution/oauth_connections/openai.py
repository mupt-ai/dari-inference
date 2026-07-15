"""OpenAI subscription OAuth connection."""

from __future__ import annotations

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
from .http import post_form, post_json
from .tokens import jwt_payload, positive_int, required_string


CLIENT_ID = "app_EMoamEEZ73f0CkXaXp7hrann"
AUTH_BASE_URL = "https://auth.openai.com"
AUTHORIZE_URL = f"{AUTH_BASE_URL}/oauth/authorize"
TOKEN_URL = f"{AUTH_BASE_URL}/oauth/token"
REDIRECT_URI = "http://localhost:1455/auth/callback"
SCOPES = "openid profile email offline_access api.connectors.read api.connectors.invoke"
FLOW_TIMEOUT = timedelta(minutes=15)
ACCOUNT_CLAIM = "https://api.openai.com/auth"


class OpenAIOAuthConnection:
    """Run the OpenAI Codex subscription OAuth protocol."""

    provider = SubscriptionOAuthProvider.OPENAI_CODEX

    async def start(self) -> SubscriptionOAuthAuthorization:
        verifier, challenge = generate_pkce_pair()
        state = random_url_safe(32)
        query = urlencode(
            {
                "response_type": "code",
                "client_id": CLIENT_ID,
                "redirect_uri": REDIRECT_URI,
                "scope": SCOPES,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "id_token_add_organizations": "true",
                "codex_cli_simplified_flow": "true",
                "state": state,
                "originator": "dari",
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
            raise ValueError("OpenAI authorization code or redirect URL is required.")
        code, returned_state = parse_authorization_response(authorization_response)
        if returned_state is not None and returned_state != expected_state:
            raise ValueError("OpenAI authorization state does not match. Start again.")
        token = await post_form(
            TOKEN_URL,
            {
                "grant_type": "authorization_code",
                "client_id": CLIENT_ID,
                "code": code,
                "code_verifier": verifier,
                "redirect_uri": REDIRECT_URI,
            },
            operation="OpenAI subscription token exchange",
        )
        return credential_from_token(token)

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
            operation="OpenAI subscription token refresh",
        )
        return credential_from_token(
            token,
            fallback_refresh_token=credential.refresh_token,
            fallback_account_id=credential.account_id,
        )


def credential_from_token(
    payload: dict[str, Any],
    *,
    fallback_refresh_token: str | None = None,
    fallback_account_id: str | None = None,
) -> SubscriptionOAuthCredential:
    access_token = required_string(payload, "access_token")
    refresh_token = payload.get("refresh_token")
    if not isinstance(refresh_token, str) or not refresh_token:
        refresh_token = fallback_refresh_token
    if not refresh_token:
        raise SubscriptionOAuthProviderError(
            "Subscription OAuth provider returned an incomplete response."
        )
    expires_at = token_expiration(payload, access_token)
    id_token = payload.get("id_token")
    account_id = account_id_from_token(id_token) if isinstance(id_token, str) else None
    account_id = (
        account_id or account_id_from_token(access_token) or fallback_account_id
    )
    if account_id is None:
        raise SubscriptionOAuthProviderError(
            "OpenAI subscription token is missing its account identifier."
        )
    return SubscriptionOAuthCredential(
        provider=SubscriptionOAuthProvider.OPENAI_CODEX,
        access_token=access_token,
        refresh_token=refresh_token,
        expires_at=expires_at,
        account_id=account_id,
    )


def account_id_from_token(access_token: str) -> str | None:
    payload = jwt_payload(access_token)
    if payload is None:
        return None
    auth = payload.get(ACCOUNT_CLAIM)
    if not isinstance(auth, dict):
        return None
    account_id = auth.get("chatgpt_account_id")
    return account_id if isinstance(account_id, str) and account_id else None


def token_expiration(
    payload: dict[str, Any],
    access_token: str,
) -> datetime:
    if payload.get("expires_in") is not None:
        expires_in = positive_int(payload["expires_in"], default=None)
        return datetime.now(tz=UTC) + timedelta(seconds=expires_in)
    token_payload = jwt_payload(access_token)
    expires_at = token_payload.get("exp") if token_payload is not None else None
    if isinstance(expires_at, (int, float)) and not isinstance(expires_at, bool):
        try:
            return datetime.fromtimestamp(expires_at, tz=UTC)
        except (OSError, OverflowError, ValueError):
            pass
    raise SubscriptionOAuthProviderError(
        "OpenAI subscription token is missing its expiration."
    )
