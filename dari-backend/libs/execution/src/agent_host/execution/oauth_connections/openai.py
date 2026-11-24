"""OpenAI subscription OAuth connection."""

from __future__ import annotations

import logging
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.error import HTTPError

from agent_host.contracts import (
    SubscriptionOAuthAuthorization,
    SubscriptionOAuthCredential,
    SubscriptionOAuthProvider,
)

from ..subscription_oauth import SubscriptionOAuthProviderError
from .http import get_json, post_form, post_json
from .tokens import jwt_payload, positive_int, required_string


CLIENT_ID = "app_EMoamEEZ73f0CkXaXp7hrann"
AUTH_BASE_URL = "https://auth.openai.com"
AUTHORIZE_URL = f"{AUTH_BASE_URL}/codex/device"
DEVICE_AUTH_URL = f"{AUTH_BASE_URL}/api/accounts/deviceauth"
TOKEN_URL = f"{AUTH_BASE_URL}/oauth/token"
REDIRECT_URI = f"{AUTH_BASE_URL}/deviceauth/callback"
FLOW_TIMEOUT = timedelta(minutes=15)
ACCOUNT_CLAIM = "https://api.openai.com/auth"
# ChatGPT's own list of the workspaces a login belongs to, with their names.
ACCOUNTS_URL = "https://chatgpt.com/backend-api/accounts/check/v4-2023-04-27"
# Plans of a personal account rather than a shared workspace.
PERSONAL_PLANS = {"free", "go", "plus", "pro"}

logger = logging.getLogger(__name__)


class OpenAIOAuthConnection:
    """Run the OpenAI Codex subscription OAuth protocol."""

    provider = SubscriptionOAuthProvider.OPENAI_CODEX

    async def start(self) -> SubscriptionOAuthAuthorization:
        payload = await post_json(
            f"{DEVICE_AUTH_URL}/usercode",
            {"client_id": CLIENT_ID},
            operation="OpenAI device code request",
        )
        user_code = required_string(
            {"user_code": payload.get("user_code") or payload.get("usercode")},
            "user_code",
        )
        return SubscriptionOAuthAuthorization(
            authorization_url=AUTHORIZE_URL,
            expires_at=datetime.now(tz=UTC) + FLOW_TIMEOUT,
            user_code=user_code,
            flow_payload={
                "device_auth_id": required_string(payload, "device_auth_id"),
                "user_code": user_code,
            },
        )

    async def complete(
        self,
        *,
        flow_payload: dict[str, Any],
        authorization_response: str,
    ) -> SubscriptionOAuthCredential:
        # The provider, not browser-supplied input, supplies the authorization code.
        try:
            approval = await post_json(
                f"{DEVICE_AUTH_URL}/token",
                {
                    "device_auth_id": required_string(flow_payload, "device_auth_id"),
                    "user_code": required_string(flow_payload, "user_code"),
                },
                operation="OpenAI device approval check",
            )
        except SubscriptionOAuthProviderError as exc:
            if isinstance(exc.__cause__, HTTPError) and exc.__cause__.code in (
                403,
                404,
            ):
                raise ValueError(
                    "OpenAI approval is still pending. Enter the code at OpenAI, "
                    "finish approval, then try again."
                ) from exc
            raise
        code = required_string(approval, "authorization_code")
        verifier = required_string(approval, "code_verifier")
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
        return await with_workspace_name(credential_from_token(token))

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
        return await with_workspace_name(
            credential_from_token(
                token,
                fallback_refresh_token=credential.refresh_token,
                fallback_account_id=credential.account_id,
            )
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
    # A refresh may return no id_token; the access token carries the same
    # ChatGPT claims, so the plan stays current either way.
    auth = (auth_claims(id_token) if isinstance(id_token, str) else {}) or auth_claims(
        access_token
    )
    plan = auth.get("chatgpt_plan_type")
    return SubscriptionOAuthCredential(
        provider=SubscriptionOAuthProvider.OPENAI_CODEX,
        access_token=access_token,
        refresh_token=refresh_token,
        expires_at=expires_at,
        account_id=account_id,
        account_email=(
            email_from_token(id_token) if isinstance(id_token, str) else None
        ),
        plan=plan.title() if isinstance(plan, str) and plan else None,
        renews_at=subscription_active_until(auth),
        workspace_id=account_id,
        workspace_name=(
            "Personal" if isinstance(plan, str) and plan in PERSONAL_PLANS else None
        ),
    )


async def with_workspace_name(
    credential: SubscriptionOAuthCredential,
) -> SubscriptionOAuthCredential:
    """Name a shared workspace from ChatGPT's account list. Display only: a
    failed lookup leaves the name out and never blocks saving the token."""
    if credential.workspace_name is not None or credential.workspace_id is None:
        return credential
    try:
        payload = await get_json(
            ACCOUNTS_URL,
            operation="OpenAI workspace lookup",
            headers={
                "Authorization": f"Bearer {credential.access_token}",
                "chatgpt-account-id": credential.workspace_id,
            },
            timeout=10,
        )
    except SubscriptionOAuthProviderError:
        logger.warning("OpenAI workspace lookup failed; workspace name not updated.")
        return credential
    accounts = payload.get("accounts")
    entry = accounts.get(credential.workspace_id) if isinstance(accounts, dict) else None
    account = entry.get("account") if isinstance(entry, dict) else None
    name = account.get("name") if isinstance(account, dict) else None
    if not isinstance(name, str) or not name:
        return credential
    return replace(credential, workspace_name=name)


def auth_claims(token: str) -> dict[str, Any]:
    payload = jwt_payload(token)
    auth = payload.get(ACCOUNT_CLAIM) if payload is not None else None
    return auth if isinstance(auth, dict) else {}


def subscription_active_until(auth: dict[str, Any]) -> datetime | None:
    """When the ChatGPT plan is paid through; an ISO string or epoch seconds."""
    value = auth.get("chatgpt_subscription_active_until")
    try:
        if isinstance(value, str) and value:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return datetime.fromtimestamp(value, tz=UTC)
    except (OSError, OverflowError, ValueError):
        pass
    return None


def email_from_token(id_token: str) -> str | None:
    payload = jwt_payload(id_token)
    email = payload.get("email") if payload is not None else None
    return email if isinstance(email, str) and email else None


def account_id_from_token(access_token: str) -> str | None:
    auth = auth_claims(access_token)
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
