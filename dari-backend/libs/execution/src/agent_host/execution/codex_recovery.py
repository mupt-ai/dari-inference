"""The ChatGPT backend endpoints Codex uses for plan usage and banked resets."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import UTC, datetime
import json
import logging
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


from agent_host.contracts import (
    SubscriptionUsage,
    SubscriptionUsageWindow,
)

from .oauth_connections.openai import PERSONAL_PLANS
from .subscription_reset import SubscriptionReset

logger = logging.getLogger(__name__)


class HttpCodexUsageClient:
    """The ChatGPT backend endpoints the Codex CLI uses for usage and resets."""

    def __init__(self, base_url: str) -> None:
        self._base_url = base_url.rstrip("/")

    async def subscription_usage(
        self, token: str, account_id: str | None
    ) -> SubscriptionUsage | None:
        """Every running window of the plan, as the accounts views show it."""
        body = await self._request("GET", "/wham/usage", token, account_id)
        return codex_usage_from_report(body, now=datetime.now(tz=UTC))

    async def resets(
        self, token: str, account_id: str | None
    ) -> list[SubscriptionReset]:
        """Every banked reset the plan can still spend, the soonest to expire first."""
        body = await self._request(
            "GET", "/wham/rate-limit-reset-credits", token, account_id
        )
        resets = [
            SubscriptionReset(
                id=credit["id"],
                label=credit.get("title")
                if isinstance(credit.get("title"), str)
                else "Full reset",
                expires_at=_timestamp(credit.get("expires_at")),
                usable=credit.get("is_supported_by_plan") is not False,
            )
            for credit in _available_credits(body)
        ]
        resets.sort(
            key=lambda reset: reset.expires_at or datetime.max.replace(tzinfo=UTC)
        )
        return resets

    async def consume_reset(
        self,
        token: str,
        account_id: str | None,
        *,
        request_id: str,
        credit_id: str,
    ) -> str:
        body = await self._request(
            "POST",
            "/wham/rate-limit-reset-credits/consume",
            token,
            account_id,
            payload={"redeem_request_id": request_id, "credit_id": credit_id},
        )
        code = body.get("code")
        return code if isinstance(code, str) else "unknown"

    async def _request(
        self,
        method: str,
        path: str,
        token: str,
        account_id: str | None,
        *,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        headers = {
            "Accept": "application/json",
            "Authorization": f"Bearer {token}",
            "User-Agent": "Dari/1.0",
        }
        if account_id:
            headers["ChatGPT-Account-Id"] = account_id
        data = None
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = Request(
            f"{self._base_url}{path}", data=data, method=method, headers=headers
        )
        return await asyncio.to_thread(_read_json, request)


def _read_json(request: Request) -> dict[str, Any]:
    try:
        with urlopen(request, timeout=8) as response:  # noqa: S310 - fixed backend URL
            decoded = json.loads(response.read())
    except HTTPError as exc:
        exc.read()
        raise RuntimeError(
            f"Codex usage request failed with status {exc.code}."
        ) from exc
    except (TimeoutError, URLError, json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise RuntimeError("Codex usage request failed.") from exc
    if not isinstance(decoded, dict):
        raise RuntimeError("Codex usage request returned an invalid response.")
    return decoded


def _available_credits(body: dict[str, Any]) -> list[dict[str, Any]]:
    credits = body.get("credits")
    return [
        credit
        for credit in (credits if isinstance(credits, list) else [])
        if isinstance(credit, dict)
        and credit.get("reset_type") == "codex_rate_limits"
        and credit.get("status") == "available"
        and isinstance(credit.get("id"), str)
    ]


def codex_usage_from_report(
    report: dict[str, Any], *, now: datetime
) -> SubscriptionUsage | None:
    """The plan's running windows from `GET /wham/usage`."""
    rate_limit = report.get("rate_limit")
    rate_limit = rate_limit if isinstance(rate_limit, dict) else {}
    windows = []
    for name, minutes in (
        ("primary_window", 5 * 60),
        ("secondary_window", 7 * 24 * 60),
    ):
        window = rate_limit.get(name)
        if not isinstance(window, dict):
            continue
        used = window.get("used_percent")
        reset_at = window.get("reset_at")
        seconds = window.get("limit_window_seconds")
        if isinstance(used, bool) or not isinstance(used, (int, float)):
            continue
        if isinstance(reset_at, bool) or not isinstance(reset_at, int):
            continue
        if isinstance(seconds, int) and not isinstance(seconds, bool) and seconds > 0:
            minutes = round(seconds / 60)
        windows.append(
            SubscriptionUsageWindow(
                minutes=minutes,
                utilization=max(0.0, min(1.0, used / 100)),
                resets_at=datetime.fromtimestamp(reset_at, tz=UTC),
            )
        )
    usage = SubscriptionUsage.from_windows(windows, now=now)
    plan = report.get("plan_type")
    if usage is None or not isinstance(plan, str) or not plan:
        return usage
    # The plan the usage is measured against, so the label follows an upgrade.
    account = {"plan": plan.title()}
    if plan in PERSONAL_PLANS:
        account["workspace_name"] = "Personal"
    return replace(usage, account=account)


def _timestamp(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
