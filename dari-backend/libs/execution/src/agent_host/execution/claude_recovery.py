"""The claude.ai endpoints Claude Code uses for plan usage and banked limit resets."""

from __future__ import annotations

import asyncio
import hashlib
from dataclasses import dataclass, replace
from datetime import UTC, datetime
import json
import logging
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


from agent_host.contracts import (
    SubscriptionUsage,
    SubscriptionUsageWindow,
)

from .oauth_connections.anthropic import profile_account
from .subscription_reset import SubscriptionReset

logger = logging.getLogger(__name__)

# Claude Code's name for limit resets granted to an account.
_PROGRAM = "cedar_ember"
# Anthropic offers grants only to the Claude Code CLI surface; the gateway's
# inference requests send the same client version.
_USER_AGENT = "claude-cli/2.1.280 (external, cli)"
# How long one usage report serves, and how long it stands in for a refused read.
_REPORT_FRESH_SECONDS = 60
_REPORT_STALE_SECONDS = 15 * 60


@dataclass(frozen=True, slots=True)
class ClaudeResetGrant:
    """A limit reset the account can claim now."""

    organization_uuid: str
    grant_id: str


class HttpClaudeResetClient:
    """The claude.ai OAuth endpoints Claude Code's `/limit-reset` uses."""

    def __init__(self, base_url: str = "https://api.anthropic.com") -> None:
        self._base_url = base_url.rstrip("/")
        # Claude limits how often an account's usage report is read, and the
        # accounts views ask for it on every listing: one report, with both
        # the windows and the resets, serves a minute of them, and a refused
        # read falls back to the last report for a while.
        self._reports: dict[str, tuple[float, dict[str, Any]]] = {}

    async def _report(self, token: str) -> dict[str, Any]:
        key = hashlib.sha256(token.encode()).hexdigest()
        now = time.monotonic()
        cached = self._reports.get(key)
        if cached is not None and now - cached[0] < _REPORT_FRESH_SECONDS:
            return cached[1]
        try:
            report = await self._request(
                "GET", "/api/oauth/usage?cedar_ember=1&skip_spend=1", token
            )
        except RuntimeError:
            if cached is not None and now - cached[0] < _REPORT_STALE_SECONDS:
                return cached[1]
            raise
        self._reports[key] = (now, report)
        return report

    def forget(self, token: str) -> None:
        """Drop the cached report, after a reset changed what it says."""
        self._reports.pop(hashlib.sha256(token.encode()).hexdigest(), None)

    async def subscription_usage(self, token: str) -> SubscriptionUsage | None:
        """The plan's 5 hour and weekly windows, as the accounts views show
        them, with the plan and organization the profile names now."""
        usage = claude_usage_from_report(
            await self._report(token), now=datetime.now(tz=UTC)
        )
        if usage is None:
            return None
        account = await profile_account(token)
        return replace(usage, account=account) if account else usage

    async def resets(self, token: str) -> list[SubscriptionReset]:
        """Every limit reset the account has left, the soonest to expire first."""
        usage = await self._report(token)
        status = usage.get("cedar_ember")
        status = status if isinstance(status, dict) else {}
        eligible = status.get("eligible") is True
        resets = [
            SubscriptionReset(
                id=grant["id"],
                label=_grant_kind(grant),
                expires_at=_timestamp(grant.get("ends_at")),
                usable=eligible and grant.get("usable_now") is True,
                remaining=grant.get("resets_left")
                if isinstance(grant.get("resets_left"), int)
                else None,
            )
            for grant in _grants(status)
            if isinstance(grant.get("resets_left"), int) and grant["resets_left"] > 0
        ]
        resets.sort(
            key=lambda reset: reset.expires_at or datetime.max.replace(tzinfo=UTC)
        )
        return resets

    async def organization_uuid(self, token: str) -> str | None:
        profile = await self._request("GET", "/api/oauth/profile", token)
        organization = profile.get("organization")
        organization_uuid = (
            organization.get("uuid") if isinstance(organization, dict) else None
        )
        return (
            organization_uuid
            if isinstance(organization_uuid, str) and organization_uuid
            else None
        )

    async def claim(
        self, token: str, grant: ClaudeResetGrant, *, request_id: str
    ) -> str:
        self.forget(token)
        body = await self._request(
            "POST",
            f"/api/organizations/{grant.organization_uuid}/reset_rate_limits",
            token,
            payload={
                "program": _PROGRAM,
                "grant_id": grant.grant_id,
                "request_id": request_id,
            },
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
        request = Request(
            f"{self._base_url}{path}", data=data, method=method, headers=headers
        )
        return await asyncio.to_thread(_read_json, request)


def _grant_kind(grant: dict[str, Any]) -> str:
    """Name a grant by the limit it clears: Claude's own labels are sentences."""
    clears = grant.get("clears")
    clears = clears if isinstance(clears, list) else []
    if "seven_day" in clears:
        return "Weekly reset"
    if "seven_day_overage_included" in clears:
        # The weekly limit Claude reports beside it as the Fable window.
        return "Fable reset"
    return "Limit reset"


def _grants(status: dict[str, Any]) -> list[dict[str, Any]]:
    grants = status.get("grants")
    return [
        grant
        for grant in (grants if isinstance(grants, list) else [])
        if isinstance(grant, dict) and isinstance(grant.get("id"), str)
    ]


def claude_usage_from_report(
    report: dict[str, Any], *, now: datetime
) -> SubscriptionUsage | None:
    """The plan's 5 hour and weekly windows from `GET /api/oauth/usage`."""
    windows = []
    for name, minutes in (("five_hour", 5 * 60), ("seven_day", 7 * 24 * 60)):
        window = report.get(name)
        if not isinstance(window, dict):
            continue
        used = window.get("utilization")
        resets_at = _timestamp(window.get("resets_at"))
        if (
            isinstance(used, bool)
            or not isinstance(used, (int, float))
            or resets_at is None
        ):
            continue
        windows.append(
            SubscriptionUsageWindow(
                minutes=minutes,
                utilization=max(0.0, min(1.0, used / 100)),
                resets_at=resets_at,
            )
        )
    return SubscriptionUsage.from_windows(windows, now=now)


def _timestamp(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _read_json(request: Request) -> dict[str, Any]:
    try:
        with urlopen(request, timeout=25) as response:  # noqa: S310 - fixed backend URL
            decoded = json.loads(response.read())
    except HTTPError as exc:
        exc.read()
        if exc.code == 429:
            raise RuntimeError(
                "Claude is limiting how often this account can be read; try again in a minute."
            ) from exc
        raise RuntimeError(
            f"Claude reset request failed with status {exc.code}."
        ) from exc
    except (TimeoutError, URLError, json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise RuntimeError("Claude reset request failed.") from exc
    if not isinstance(decoded, dict):
        raise RuntimeError("Claude reset request returned an invalid response.")
    return decoded
