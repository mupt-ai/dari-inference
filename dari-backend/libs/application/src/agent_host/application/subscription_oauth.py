"""Application orchestration for subscription OAuth credentials."""

from __future__ import annotations

from dataclasses import asdict
from datetime import UTC, datetime, timedelta
import json
from typing import Any, Protocol

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.contracts import (
    OrganizationCredentialSummary,
    SubscriptionOAuthAuthorization,
    SubscriptionOAuthCredential,
    SubscriptionOAuthProvider,
    SubscriptionOAuthStart,
)
from agent_host.db import LocalSubscription, OrganizationCredential

from .credentials import (
    CredentialCipher,
    OrganizationCredentialService,
    normalize_environment_variable_name,
    same_subscription_account,
)
from .organizations import _require_membership


_SUBSCRIPTION_CREDENTIAL_NAMES = {
    SubscriptionOAuthProvider.OPENAI_CODEX: "OPENAI_CODEX_OAUTH_TOKEN",
    SubscriptionOAuthProvider.ANTHROPIC_CLAUDE_CODE: "ANTHROPIC_CLAUDE_CODE_OAUTH_TOKEN",
    SubscriptionOAuthProvider.META_MUSE: "META_MUSE_OAUTH_TOKEN",
    SubscriptionOAuthProvider.OPENCODE_GO: "OPENCODE_GO_OAUTH_TOKEN",
    SubscriptionOAuthProvider.XAI_GROK: "XAI_GROK_OAUTH_TOKEN",
    SubscriptionOAuthProvider.VERCEL_TOKEN_PASS: "VERCEL_TOKEN_PASS_API_KEY",
}

_PROVIDER_LABELS = {
    SubscriptionOAuthProvider.OPENAI_CODEX: "ChatGPT",
    SubscriptionOAuthProvider.ANTHROPIC_CLAUDE_CODE: "Claude",
    SubscriptionOAuthProvider.META_MUSE: "Muse Code",
    SubscriptionOAuthProvider.OPENCODE_GO: "OpenCode Go",
    SubscriptionOAuthProvider.XAI_GROK: "Grok",
    SubscriptionOAuthProvider.VERCEL_TOKEN_PASS: "Vercel Token Pass",
}

_FLOW_KEYS = {
    "version",
    "provider",
    "organization_id",
    "user_id",
    "expires_at",
    "flow_payload",
}
_LINK_FLOW_KEYS = {"version", "link", "provider", "expires_at", "flow_payload"}


class SubscriptionAccountConnectedError(ValueError):
    """A sign-in whose account this user already has connected on Dari or on
    one of their computers. The message says where it lives and how to move it."""


class SubscriptionOAuthClient(Protocol):
    """Provider-specific OAuth operations used by the application layer."""

    async def start(
        self,
        provider: SubscriptionOAuthProvider,
    ) -> SubscriptionOAuthAuthorization:
        """Start one provider authorization flow."""

    async def complete(
        self,
        provider: SubscriptionOAuthProvider,
        *,
        flow_payload: dict[str, Any],
        authorization_response: str,
    ) -> SubscriptionOAuthCredential:
        """Complete one provider authorization flow."""

    async def refresh(
        self,
        credential: SubscriptionOAuthCredential,
    ) -> SubscriptionOAuthCredential:
        """Refresh one expired or nearly expired provider credential."""


class OrganizationCredentialOAuthService:
    """Authorize subscriptions and persist their tokens as user credentials."""

    def __init__(
        self,
        *,
        cipher: CredentialCipher,
        credential_service: OrganizationCredentialService,
        oauth_client: SubscriptionOAuthClient,
    ) -> None:
        self._cipher = cipher
        self._credential_service = credential_service
        self._oauth_client = oauth_client

    async def start(
        self,
        session: AsyncSession,
        organization_id: str,
        provider: SubscriptionOAuthProvider,
        *,
        user_id: str,
        credential_name: str | None = None,
        moving_from: str | None = None,
    ) -> SubscriptionOAuthStart:
        """Start a user-scoped subscription authorization flow.

        `credential_name` reconnects that subscription instead of adding one.
        `moving_from` is the plan on one of the user's computers this sign-in
        moves to Dari, by its gateway's id for it: its account is not a
        second copy, since the caller disconnects it there next.
        """
        await _require_membership(
            session,
            organization_id=organization_id,
            user_id=user_id,
        )
        authorization = await self._oauth_client.start(provider)
        flow_state = {
            "version": 1,
            "provider": provider.value,
            "organization_id": organization_id,
            "user_id": user_id,
            "expires_at": authorization.expires_at.timestamp(),
            "flow_payload": authorization.flow_payload,
        }
        # Replicas from before reconnect targeting reject unknown keys, so
        # adding a subscription keeps that session shape across a rollout.
        if credential_name is not None:
            flow_state["credential_name"] = credential_name
        if moving_from is not None:
            flow_state["moving_from"] = moving_from
        session_token = await self._seal(flow_state)
        return SubscriptionOAuthStart(
            provider=provider,
            session_token=session_token,
            authorization_url=authorization.authorization_url,
            user_code=authorization.user_code,
            expires_at=authorization.expires_at,
        )

    async def complete(
        self,
        session: AsyncSession,
        organization_id: str,
        *,
        session_token: str,
        authorization_response: str,
        user_id: str,
    ) -> OrganizationCredentialSummary:
        """Complete a flow, reconnecting or adding one subscription credential."""
        await _require_membership(
            session,
            organization_id=organization_id,
            user_id=user_id,
        )
        state = await self._decode_session_token(session_token)
        if state["organization_id"] != organization_id or state["user_id"] != user_id:
            raise ValueError(
                "Subscription authorization session does not match this user and organization."
            )
        credential = await self._exchange(state, authorization_response)
        return await self._store(
            session,
            organization_id,
            user_id=user_id,
            credential=credential,
            reconnect_name=state.get("credential_name"),
            moving_from=state.get("moving_from"),
        )

    async def link_sign_in_ticket(self, *, user_id: str, state: str) -> str:
        """A sealed note that this user signed in to Dari Link for ``state``."""
        return await self._seal(
            {
                "version": 1,
                "sign_in": True,
                "user_id": user_id,
                "state": state,
                "issued_at": round(datetime.now(tz=UTC).timestamp() * 1000),
            }
        )

    async def _exchange(
        self, state: dict[str, Any], authorization_response: str
    ) -> SubscriptionOAuthCredential:
        if state["expires_at"] <= datetime.now(tz=UTC).timestamp():
            raise ValueError(
                "Subscription authorization session has expired. Start again."
            )
        provider = SubscriptionOAuthProvider(state["provider"])
        credential = await self._oauth_client.complete(
            provider,
            flow_payload=state["flow_payload"],
            authorization_response=authorization_response,
        )
        if credential.provider != provider:
            raise RuntimeError(
                "Subscription OAuth provider returned an invalid credential."
            )
        return credential

    async def _store(
        self,
        session: AsyncSession,
        organization_id: str,
        *,
        user_id: str,
        credential: SubscriptionOAuthCredential,
        reconnect_name: str | None = None,
        moving_from: str | None = None,
    ) -> OrganizationCredentialSummary:
        await self._refuse_connected_elsewhere(
            session,
            user_id=user_id,
            credential=credential,
            reconnect_name=reconnect_name,
            moving_from=moving_from,
        )
        encrypted_value = await self._cipher.encrypt(
            serialize_subscription_oauth_credential(credential)
        )
        stored = await self._credential_service.upsert_oauth_credential(
            session,
            organization_id,
            name=_SUBSCRIPTION_CREDENTIAL_NAMES[credential.provider],
            reconnect_name=reconnect_name,
            credential=credential,
            encrypted_value=encrypted_value,
            user_id=user_id,
        )
        return stored.credential

    async def _refuse_connected_elsewhere(
        self,
        session: AsyncSession,
        *,
        user_id: str,
        credential: SubscriptionOAuthCredential,
        reconnect_name: str | None,
        moving_from: str | None = None,
    ) -> None:
        """Refuse a second copy of an account this user already has connected.

        Reconnecting the plan that already holds the account is allowed, and so
        is a sign-in to an account no other plan of the user holds. Hosted plans
        match by the rule that picks which connection a sign-in replaces; plans
        on the user's computers match by account id, or by email when one side
        has no id (Claude Code sign-ins carry only an email). The computer plan
        ``moving_from`` names is being moved here and is not a copy.
        """
        records = list(
            await session.scalars(
                select(OrganizationCredential).where(
                    OrganizationCredential.scope == "user",
                    OrganizationCredential.owner_user_id == user_id,
                    OrganizationCredential.deleted_at.is_(None),
                    OrganizationCredential.credential_kind == "oauth",
                    OrganizationCredential.oauth_provider == credential.provider.value,
                )
            )
        )
        target: OrganizationCredential | None = None
        if reconnect_name is not None:
            wanted = normalize_environment_variable_name(reconnect_name)
            target = next((r for r in records if r.name == wanted), None)
            if target is not None and same_subscription_account(target, credential):
                return
        label = _PROVIDER_LABELS[credential.provider]
        for record in records:
            if record is not target and same_subscription_account(record, credential):
                raise SubscriptionAccountConnectedError(
                    f"This {label} account is already connected on Dari as {record.name}. "
                    f"Reconnect that plan with `dari accounts subscription connect --reconnect {record.name}`, "
                    "or disconnect it first."
                )
        # A connected gateway reports its plans at least hourly; a computer
        # silent for a day is gone and no longer holds its accounts.
        computers = await session.scalars(
            select(LocalSubscription).where(
                LocalSubscription.owner_user_id == user_id,
                LocalSubscription.provider == credential.provider.value,
                LocalSubscription.updated_at > datetime.now(UTC) - timedelta(days=1),
            )
        )
        for row in computers:
            if row.local_id != moving_from and _same_connected_account(
                row.account_id, row.account_email, credential
            ):
                raise SubscriptionAccountConnectedError(
                    f"This {label} account is already connected on {row.gateway_name}. "
                    "Run `dari accounts subscription connect` there again and choose Move, "
                    "or disconnect it there first."
                )

    async def _seal(self, value: dict[str, Any]) -> str:
        return await self._cipher.encrypt(
            json.dumps(value, separators=(",", ":"), sort_keys=True)
        )

    async def _unseal(self, token: str) -> dict[str, Any]:
        """A sealed object of version 1; ValueError for anything else."""
        try:
            decoded = json.loads(
                await self._cipher.decrypt(token, key_name=self._cipher.key_name)
            )
        except Exception as exc:
            raise ValueError("Invalid sealed value.") from exc
        if not isinstance(decoded, dict) or decoded.get("version") != 1:
            raise ValueError("Invalid sealed value.")
        return decoded

    async def _decode_session_token(
        self, session_token: str, *, link: bool = False
    ) -> dict[str, Any]:
        try:
            decoded = await self._unseal(session_token)
        except ValueError as exc:
            raise ValueError("Invalid subscription authorization session.") from exc
        if link:
            # A Dari Link flow is bound to no user or organization.
            if set(decoded) != _LINK_FLOW_KEYS or decoded["link"] is not True:
                raise ValueError("Invalid subscription authorization session.")
        else:
            # credential_name and moving_from are set only when they apply.
            if set(decoded) - {"credential_name", "moving_from"} != _FLOW_KEYS:
                raise ValueError("Invalid subscription authorization session.")
            for optional in ("credential_name", "moving_from"):
                if decoded.get(optional) is not None and not isinstance(
                    decoded[optional], str
                ):
                    raise ValueError("Invalid subscription authorization session.")
            if not isinstance(decoded.get("organization_id"), str) or not isinstance(
                decoded.get("user_id"), str
            ):
                raise ValueError("Invalid subscription authorization session.")
        if not isinstance(decoded.get("expires_at"), (int, float)) or not isinstance(
            decoded.get("flow_payload"), dict
        ):
            raise ValueError("Invalid subscription authorization session.")
        try:
            SubscriptionOAuthProvider(decoded.get("provider"))
        except ValueError as exc:
            raise ValueError("Invalid subscription authorization session.") from exc
        return decoded


def _same_connected_account(
    account_id: str | None,
    account_email: str | None,
    credential: SubscriptionOAuthCredential,
) -> bool:
    """Whether a plan on one of the user's computers holds the account a sign-in brings."""
    if account_id is not None and credential.account_id is not None:
        return account_id == credential.account_id
    return (
        account_email is not None
        and credential.account_email is not None
        and account_email.lower() == credential.account_email.lower()
    )


def serialize_subscription_oauth_credential(
    credential: SubscriptionOAuthCredential,
) -> str:
    """Serialize an OAuth credential for encrypted persistence."""
    payload = asdict(credential)
    for display_only in (
        "account_email",
        "plan",
        "renews_at",
        "workspace_id",
        "workspace_name",
    ):
        del payload[display_only]
    payload["provider"] = credential.provider.value
    payload["expires_at"] = credential.expires_at.timestamp()
    payload["version"] = 1
    return json.dumps(payload, separators=(",", ":"), sort_keys=True)


def deserialize_subscription_oauth_credential(
    value: str,
) -> SubscriptionOAuthCredential:
    """Validate and deserialize one decrypted OAuth credential bundle."""
    try:
        payload = json.loads(value)
    except json.JSONDecodeError as exc:
        raise ValueError("Stored subscription credential is invalid.") from exc
    if not isinstance(payload, dict) or payload.get("version") != 1:
        raise ValueError("Stored subscription credential is invalid.")
    allowed = {
        "version",
        "provider",
        "access_token",
        "refresh_token",
        "expires_at",
        "account_id",
    }
    if set(payload) != allowed:
        raise ValueError("Stored subscription credential is invalid.")
    access_token = payload.get("access_token")
    refresh_token = payload.get("refresh_token")
    expires_at = payload.get("expires_at")
    account_id = payload.get("account_id")
    if not isinstance(access_token, str) or not access_token:
        raise ValueError("Stored subscription credential is invalid.")
    if not isinstance(refresh_token, str) or not refresh_token:
        raise ValueError("Stored subscription credential is invalid.")
    if not isinstance(expires_at, (int, float)):
        raise ValueError("Stored subscription credential is invalid.")
    if account_id is not None and not isinstance(account_id, str):
        raise ValueError("Stored subscription credential is invalid.")
    try:
        provider = SubscriptionOAuthProvider(payload.get("provider"))
        expires_at_datetime = datetime.fromtimestamp(expires_at, tz=UTC)
    except (ValueError, OSError, OverflowError) as exc:
        raise ValueError("Stored subscription credential is invalid.") from exc
    return SubscriptionOAuthCredential(
        provider=provider,
        access_token=access_token,
        refresh_token=refresh_token,
        expires_at=expires_at_datetime,
        account_id=account_id,
    )
