"""Reconcile exhausted ChatGPT subscriptions with Codex's own usage report."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, replace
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
from agent_host.contracts import (
    SubscriptionOAuthProvider,
    SubscriptionUsage,
    SubscriptionUsageWindow,
)
from agent_host.db import OrganizationCredential

from .oauth_connections.openai import PERSONAL_PLANS
from .organization_credentials import OrganizationCredentialResolver
from .subscription_reset import SubscriptionReset

logger = logging.getLogger(__name__)

# A window this full is the one blocking the plan.
_EXHAUSTED_PERCENT = 99.0
# Redeeming twice for one outage must reuse the same request id.
_REDEEM_NAMESPACE = uuid.UUID("5f0b3d1e-6a43-4f0e-9a4f-1c2d0b8e7a11")


@dataclass(frozen=True, slots=True)
class CodexUsage:
    """The parts of `GET /wham/usage` that decide when a plan returns."""

    allowed: bool | None
    limit_reached: bool | None
    # (used_percent, reset_at unix seconds) for the primary and weekly windows.
    windows: tuple[tuple[float, int | None], ...]
    available_resets: int


class CodexUsageClient(Protocol):
    async def usage(self, token: str, account_id: str | None) -> CodexUsage: ...

    async def reset_credit_ids(self, token: str, account_id: str | None) -> list[str]: ...

    async def consume_reset(
        self,
        token: str,
        account_id: str | None,
        *,
        request_id: str,
        credit_id: str,
    ) -> str: ...


def natural_recovery(usage: CodexUsage, now: datetime) -> datetime | None:
    """When a blocked plan returns on its own: the latest exhausted window's reset."""
    if usage.allowed is not False and usage.limit_reached is not True:
        return None
    resets = [
        datetime.fromtimestamp(reset_at, tz=UTC)
        for used_percent, reset_at in usage.windows
        if used_percent >= _EXHAUSTED_PERCENT and reset_at is not None
    ]
    future = [reset for reset in resets if reset > now]
    return max(future, default=None)


class CodexSubscriptionRecovery:
    """Correct a held ChatGPT subscription's return time, and recover the pool.

    Runs after a usage-limit hold lands. Codex's usage report replaces a guessed
    or short reset with the real one (holds only ever get longer). When every
    ChatGPT subscription is then held, a subscription Codex already allows is
    readmitted, and otherwise one banked reset is redeemed on the subscription
    that would stay out longest, among those whose owner turned redemption on.
    """

    def __init__(
        self,
        *,
        resolver: OrganizationCredentialResolver,
        usage_client: CodexUsageClient,
    ) -> None:
        self._resolver = resolver
        self._usage_client = usage_client

    async def reconcile(
        self,
        session: AsyncSession,
        *,
        user_id: str,
        held_credential_id: str,
    ) -> bool:
        """Return whether a ChatGPT subscription now serves this user."""
        records = await live_user_subscriptions(
            session, user_id=user_id, provider=SubscriptionOAuthProvider.OPENAI_CODEX
        )
        now = datetime.now(tz=UTC)
        usages: dict[str, CodexUsage | None] = {}
        held = next((r for r in records if r.id == held_credential_id), None)
        if held is not None:
            usages[held.id] = await self._usage(session, held)
            recovery = _recovery(usages[held.id], now)
            if recovery is not None and recovery > _until(held):
                held.unavailable_until = recovery
        if active_user_subscription(records) is None:
            await self._recover_pool(session, records, usages, now, held_credential_id)
        recovered = activate_user_subscription(records) is not None
        await session.commit()
        return recovered

    async def _recover_pool(
        self,
        session: AsyncSession,
        records: list[OrganizationCredential],
        usages: dict[str, CodexUsage | None],
        now: datetime,
        held_credential_id: str,
    ) -> None:
        candidates: list[tuple[datetime, str, OrganizationCredential]] = []
        for record in records:
            if record.id not in usages:
                usages[record.id] = await self._usage(session, record)
            usage = usages[record.id]
            if usage is None:
                continue
            # The just-exhausted plan's report can lag its own 429.
            if usage.allowed is True and record.id != held_credential_id:
                _readmit(record)
                return
            recovery = natural_recovery(usage, now)
            if record.auto_redeem_resets and recovery is not None and usage.available_resets > 0:
                candidates.append((recovery, record.id, record))
        # The subscription that would stay out longest gains the most from a reset.
        for recovery, _, record in sorted(
            candidates, key=lambda c: (c[0], c[1]), reverse=True
        ):
            outcome = await self._redeem(session, record, recovery)
            if outcome == "restored":
                _readmit(record)
            # At most one credit per outage, even when Codex has not caught up.
            if outcome != "skipped":
                return

    async def _redeem(
        self,
        session: AsyncSession,
        record: OrganizationCredential,
        recovery: datetime,
    ) -> Literal["skipped", "spent", "restored"]:
        try:
            token, account_id = await self._resolver.subscription_access(session, record)
            credit_ids = await self._usage_client.reset_credit_ids(token, account_id)
        except Exception:
            logger.exception("codex reset credit read failed")
            return "skipped"
        if not credit_ids:
            return "skipped"
        try:
            outcome = await self._usage_client.consume_reset(
                token,
                account_id,
                # One outage is one exhausted window, so its reset names it.
                request_id=str(
                    uuid.uuid5(
                        _REDEEM_NAMESPACE, f"{record.id}:{int(recovery.timestamp())}"
                    )
                ),
                credit_id=credit_ids[0],
            )
        except Exception:
            # The credit may have been spent; never risk a second one.
            logger.exception("codex reset redemption failed")
            return "spent"
        if outcome == "reset":
            # Codex just restored this plan; its usage report may still lag.
            return "restored"
        if outcome in {"no_credit", "nothing_to_reset"}:
            # Codex declined without spending a credit; try another subscription.
            logger.info("codex reset redemption declined", extra={"outcome": outcome})
            return "skipped"
        if outcome != "already_redeemed":
            # An unrecognized answer may still have spent the credit.
            logger.warning("codex reset redemption outcome unknown", extra={"outcome": outcome})
            return "spent"
        # A repeat for this outage: readmit only once Codex confirms the plan serves.
        try:
            confirmed = (await self._usage_client.usage(token, account_id)).allowed is True
        except Exception:
            logger.exception("codex usage read failed")
            confirmed = False
        return "restored" if confirmed else "spent"

    async def _usage(
        self,
        session: AsyncSession,
        record: OrganizationCredential,
    ) -> CodexUsage | None:
        try:
            token, account_id = await self._resolver.subscription_access(session, record)
            return await self._usage_client.usage(token, account_id)
        except Exception:
            # The usage report only refines a hold that already landed.
            logger.exception("codex usage read failed")
            return None


def _recovery(usage: CodexUsage | None, now: datetime) -> datetime | None:
    return natural_recovery(usage, now) if usage is not None else None


def _until(record: OrganizationCredential) -> datetime:
    until = record.unavailable_until
    if until is None:
        return datetime.min.replace(tzinfo=UTC)
    return until if until.tzinfo is not None else until.replace(tzinfo=UTC)


def _readmit(record: OrganizationCredential) -> None:
    record.unavailable_until = None
    record.unavailable_reason = None


class HttpCodexUsageClient:
    """The ChatGPT backend endpoints the Codex CLI uses for usage and resets."""

    def __init__(self, base_url: str) -> None:
        self._base_url = base_url.rstrip("/")

    async def usage(self, token: str, account_id: str | None) -> CodexUsage:
        body = await self._request("GET", "/wham/usage", token, account_id)
        rate_limit = body.get("rate_limit")
        rate_limit = rate_limit if isinstance(rate_limit, dict) else {}
        windows = tuple(
            _window(rate_limit.get(name)) for name in ("primary_window", "secondary_window")
        )
        credits = body.get("rate_limit_reset_credits")
        available = credits.get("available_count") if isinstance(credits, dict) else 0
        return CodexUsage(
            allowed=_bool(rate_limit.get("allowed")),
            limit_reached=_bool(rate_limit.get("limit_reached")),
            windows=tuple(window for window in windows if window is not None),
            available_resets=max(available, 0) if isinstance(available, int) else 0,
        )

    async def subscription_usage(
        self, token: str, account_id: str | None
    ) -> SubscriptionUsage | None:
        """Every running window of the plan, as the accounts views show it."""
        body = await self._request("GET", "/wham/usage", token, account_id)
        return codex_usage_from_report(body, now=datetime.now(tz=UTC))

    async def resets(self, token: str, account_id: str | None) -> list[SubscriptionReset]:
        """Every banked reset the plan can still spend, the soonest to expire first."""
        body = await self._request("GET", "/wham/rate-limit-reset-credits", token, account_id)
        resets = [
            SubscriptionReset(
                id=credit["id"],
                label=credit.get("title") if isinstance(credit.get("title"), str) else "Full reset",
                expires_at=_timestamp(credit.get("expires_at")),
                usable=credit.get("is_supported_by_plan") is not False,
            )
            for credit in _available_credits(body)
        ]
        resets.sort(key=lambda reset: reset.expires_at or datetime.max.replace(tzinfo=UTC))
        return resets

    async def reset_credit_ids(self, token: str, account_id: str | None) -> list[str]:
        body = await self._request("GET", "/wham/rate-limit-reset-credits", token, account_id)
        credits = [
            credit
            for credit in body.get("credits", [])
            if isinstance(credit, dict)
            and credit.get("reset_type") == "codex_rate_limits"
            and credit.get("status") == "available"
            and isinstance(credit.get("id"), str)
        ]
        # Spend the credit that expires first.
        credits.sort(key=lambda credit: credit.get("expires_at") or "~")
        return [credit["id"] for credit in credits]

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
        request = Request(f"{self._base_url}{path}", data=data, method=method, headers=headers)
        return await asyncio.to_thread(_read_json, request)


def _read_json(request: Request) -> dict[str, Any]:
    try:
        with urlopen(request, timeout=8) as response:  # noqa: S310 - fixed backend URL
            decoded = json.loads(response.read())
    except HTTPError as exc:
        exc.read()
        raise RuntimeError(f"Codex usage request failed with status {exc.code}.") from exc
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


def codex_usage_from_report(report: dict[str, Any], *, now: datetime) -> SubscriptionUsage | None:
    """The plan's running windows from `GET /wham/usage`."""
    rate_limit = report.get("rate_limit")
    rate_limit = rate_limit if isinstance(rate_limit, dict) else {}
    windows = []
    for name, minutes in (("primary_window", 5 * 60), ("secondary_window", 7 * 24 * 60)):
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


def _window(value: object) -> tuple[float, int | None] | None:
    if not isinstance(value, dict):
        return None
    used = value.get("used_percent")
    reset_at = value.get("reset_at")
    if not isinstance(used, (int, float)) or isinstance(used, bool):
        return None
    return (
        float(used),
        reset_at if isinstance(reset_at, int) and not isinstance(reset_at, bool) else None,
    )


def _bool(value: object) -> bool | None:
    return value if isinstance(value, bool) else None
