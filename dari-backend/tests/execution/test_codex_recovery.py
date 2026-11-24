from __future__ import annotations

from datetime import UTC, datetime, timedelta
import json
from typing import Any

import pytest

from agent_host.execution import (
    HttpCodexUsageClient,
)
from agent_host.execution import codex_recovery


@pytest.mark.asyncio
async def test_http_client_consumes_a_reset_credit(monkeypatch) -> None:
    requests: list[tuple[str, str, dict[str, str], Any]] = []
    responses = {
        "/wham/usage": {
            "account_id": "acct-1",
            "rate_limit": {
                "allowed": False,
                "limit_reached": True,
                "primary_window": {"used_percent": 100, "reset_at": 1_900_000_000},
                "secondary_window": {"used_percent": 42.5, "reset_at": None},
            },
            "rate_limit_reset_credits": {"available_count": 2},
        },
        "/wham/rate-limit-reset-credits": {
            "credits": [
                {
                    "id": "late",
                    "reset_type": "codex_rate_limits",
                    "status": "available",
                    "expires_at": "2027-01-01T00:00:00Z",
                },
                {"id": "used", "reset_type": "codex_rate_limits", "status": "redeemed"},
                {
                    "id": "soon",
                    "reset_type": "codex_rate_limits",
                    "status": "available",
                    "expires_at": "2026-11-01T00:00:00Z",
                },
            ]
        },
        "/wham/rate-limit-reset-credits/consume": {"code": "reset"},
    }

    def fake_read_json(request):
        path = request.full_url.removeprefix("https://codex.example.test")
        body = json.loads(request.data) if request.data else None
        requests.append(
            (request.get_method(), path, dict(request.header_items()), body)
        )
        return responses[path]

    monkeypatch.setattr(codex_recovery, "_read_json", fake_read_json)
    client = HttpCodexUsageClient("https://codex.example.test/")

    assert (
        await client.consume_reset(
            "tok", "acct-1", request_id="req-1", credit_id="soon"
        )
        == "reset"
    )
    method, path, headers, body = requests[-1]
    assert (method, path, body) == (
        "POST",
        "/wham/rate-limit-reset-credits/consume",
        {"redeem_request_id": "req-1", "credit_id": "soon"},
    )
    assert headers["Authorization"] == "Bearer tok"
    assert headers["Chatgpt-account-id"] == "acct-1"


@pytest.mark.asyncio
async def test_http_client_reads_usage_windows_and_resets(monkeypatch) -> None:
    from agent_host.execution import codex_recovery

    reset_at = int((datetime.now(tz=UTC) + timedelta(hours=6)).timestamp())
    responses: dict[str, dict[str, Any]] = {
        "/wham/usage": {
            "plan_type": "pro",
            "rate_limit": {
                "primary_window": {
                    "used_percent": 100,
                    "limit_window_seconds": 604800,
                    "reset_at": reset_at,
                },
                "secondary_window": None,
            },
        },
        "/wham/rate-limit-reset-credits": {
            "credits": [
                {
                    "id": "late",
                    "reset_type": "codex_rate_limits",
                    "status": "available",
                    "title": "Full reset",
                    "expires_at": "2026-12-12T22:27:22.163646Z",
                },
                {"id": "used", "reset_type": "codex_rate_limits", "status": "redeemed"},
                {
                    "id": "soon",
                    "reset_type": "codex_rate_limits",
                    "status": "available",
                    "is_supported_by_plan": False,
                    "expires_at": "2026-11-30T19:59:24Z",
                },
            ]
        },
    }
    monkeypatch.setattr(
        codex_recovery,
        "_read_json",
        lambda request: responses[
            request.full_url.removeprefix("https://codex.example.test")
        ],
    )
    client = HttpCodexUsageClient("https://codex.example.test")

    usage = await client.subscription_usage("tok", None)
    assert usage is not None
    # The label follows the plan the usage is measured against.
    assert usage.account == {"plan": "Pro", "workspace_name": "Personal"}
    # The window's own length names it: a weekly-only plan reads as Weekly.
    assert [(w.label, w.utilization) for w in usage.windows] == [("Weekly", 1.0)]
    assert [
        (r.id, r.label, r.expires_at.day, r.usable)
        for r in await client.resets("tok", None)
    ] == [
        ("soon", "Full reset", 30, False),
        ("late", "Full reset", 12, True),
    ]
