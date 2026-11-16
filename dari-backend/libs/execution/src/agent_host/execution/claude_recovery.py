"""Spend a banked Claude Code limit reset when every Claude subscription is held."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime
import json
import logging
from typing import Any, Literal, Protocol
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.application import (
    activate_user_subscription,
    active_user_subscription,
    live_user_subscriptions,
)
from agent_host.contracts import SubscriptionOAuthProvider
from agent_host.db import OrganizationCredential

from .organization_credentials import OrganizationCredentialResolver

logger = logging.getLogger(__name__)

# Claude Code's name for limit resets granted to an account.
_PROGRAM = "cedar_ember"
# Anthropic offers grants only to the Claude Code CLI surface; the gateway's
# inference requests send the same client version.
_USER_AGENT = "claude-cli/2.1.280 (external, cli)"
# Claiming twice for one outage must reuse the same request id.
_CLAIM_NAMESPACE = uuid.UUID("9b6e2f4a-3c1d-4e8b-a7f0-2d5c8e1b6a93")


@dataclass(frozen=True, slots=True)
class ClaudeResetGrant:
    """A limit reset the account can claim now."""

    organization_uuid: str
    grant_id: str


class ClaudeResetClient(Protocol):
    async def usable_grant(self, token: str) -> ClaudeResetGrant | None: ...

    async def claim(self, token: str, grant: ClaudeResetGrant, *, request_id: str) -> str: ...


class ClaudeSubscriptionRecovery:
    """Recover a fully held Claude Code pool with one banked limit reset.

    Runs after a usage-limit hold lands. When every Claude Code subscription of
    the user is then held, one reset is claimed on the subscription that would
    stay out longest, among those whose owner turned resets on.
    """

    def __init__(
        self,
        *,
        resolver: OrganizationCredentialResolver,
        reset_client: ClaudeResetClient,
    ) -> None:
        self._resolver = resolver
        self._reset_client = reset_client

    async def reconcile(self, session: AsyncSession, *, user_id: str) -> bool:
        """Return whether a Claude Code subscription now serves this user."""
        records = await live_user_subscriptions(
            session, user_id=user_id, provider=SubscriptionOAuthProvider.ANTHROPIC_CLAUDE_CODE
        )
        if active_user_subscription(records) is None:
            await self._recover_pool(session, records)
        recovered = activate_user_subscription(records) is not None
        await session.commit()
        return recovered

    async def _recover_pool(
        self, session: AsyncSession, records: list[OrganizationCredential]
    ) -> None:
        now = datetime.now(tz=UTC)
        candidates = sorted(
            (
                (until, record.id, record)
                for record in records
                if record.auto_redeem_resets and (until := _until(record)) > now
            ),
            key=lambda c: (c[0], c[1]),
            reverse=True,
        )
        # The subscription that would stay out longest gains the most from a reset.
        for until, _, record in candidates:
            outcome = await self._claim(session, record, until)
            if outcome == "restored":
                _readmit(record)
            # At most one reset per outage.
            if outcome != "skipped":
                return

    async def _claim(
        self,
        session: AsyncSession,
        record: OrganizationCredential,
        until: datetime,
    ) -> Literal["skipped", "spent", "restored"]:
        try:
            token, _ = await self._resolver.subscription_access(session, record)
            grant = await self._reset_client.usable_grant(token)
        except Exception:
            logger.exception("claude reset grant read failed")
            return "skipped"
        if grant is None:
            return "skipped"
        try:
            result = await self._reset_client.claim(
                token,
                grant,
                # One outage is one held window, so its end names it.
                request_id=str(uuid.uuid5(_CLAIM_NAMESPACE, f"{record.id}:{int(until.timestamp())}")),
            )
        except Exception:
            # The reset may have been spent; never risk a second one.
            logger.exception("claude reset claim failed")
            return "spent"
        if result == "reset":
            return "restored"
        if result in {"not_limited", "ineligible", "cooldown"}:
            # Claude declined without spending a reset; try another subscription.
            logger.info("claude reset claim declined", extra={"result": result})
            return "skipped"
        # already_used, unavailable, or an unknown answer may have spent it.
        logger.warning("claude reset claim not confirmed", extra={"result": result})
        return "spent"


def _until(record: OrganizationCredential) -> datetime:
    until = record.unavailable_until
    if until is None:
        return datetime.min.replace(tzinfo=UTC)
    return until if until.tzinfo is not None else until.replace(tzinfo=UTC)


def _readmit(record: OrganizationCredential) -> None:
    record.unavailable_until = None
    record.unavailable_reason = None


class HttpClaudeResetClient:
    """The claude.ai OAuth endpoints Claude Code's `/limit-reset` uses."""

    def __init__(self, base_url: str = "https://api.anthropic.com") -> None:
        self._base_url = base_url.rstrip("/")

    async def usable_grant(self, token: str) -> ClaudeResetGrant | None:
        usage = await self._request("GET", "/api/oauth/usage?cedar_ember=1&skip_spend=1", token)
        status = usage.get("cedar_ember")
        if not isinstance(status, dict) or status.get("eligible") is not True:
            return None
        grant_id = status.get("next_grant_id")
        grants = status.get("grants")
        grant = next(
            (
                g
                for g in (grants if isinstance(grants, list) else [])
                if isinstance(g, dict) and g.get("id") == grant_id
            ),
            None,
        )
        if not isinstance(grant_id, str) or grant is None or grant.get("usable_now") is not True:
            return None
        profile = await self._request("GET", "/api/oauth/profile", token)
        organization = profile.get("organization")
        organization_uuid = organization.get("uuid") if isinstance(organization, dict) else None
        if not isinstance(organization_uuid, str) or not organization_uuid:
            return None
        return ClaudeResetGrant(organization_uuid=organization_uuid, grant_id=grant_id)

    async def claim(self, token: str, grant: ClaudeResetGrant, *, request_id: str) -> str:
        body = await self._request(
            "POST",
            f"/api/organizations/{grant.organization_uuid}/reset_rate_limits",
            token,
            payload={"program": _PROGRAM, "grant_id": grant.grant_id, "request_id": request_id},
        )
        result = body.get("result")
        return result if isinstance(result, str) else "unknown"

    async def _request(
        self,
        method: str,
        path: str,
        token: str,
        *,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        headers = {
            "Accept": "application/json",
            "Authorization": f"Bearer {token}",
            "anthropic-beta": "oauth-2025-04-20",
            "User-Agent": _USER_AGENT,
        }
        data = None
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = Request(f"{self._base_url}{path}", data=data, method=method, headers=headers)
        return await asyncio.to_thread(_read_json, request)


def _read_json(request: Request) -> dict[str, Any]:
    try:
        with urlopen(request, timeout=25) as response:  # noqa: S310 - fixed backend URL
            decoded = json.loads(response.read())
    except HTTPError as exc:
        exc.read()
        raise RuntimeError(f"Claude reset request failed with status {exc.code}.") from exc
    except (TimeoutError, URLError, json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise RuntimeError("Claude reset request failed.") from exc
    if not isinstance(decoded, dict):
        raise RuntimeError("Claude reset request returned an invalid response.")
    return decoded
