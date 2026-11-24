from __future__ import annotations

import json
from typing import Any

import pytest

from agent_host.execution import (
    ClaudeResetGrant,
    HttpClaudeResetClient,
)
from agent_host.execution import claude_recovery


@pytest.mark.asyncio
async def test_http_client_claims_a_grant(monkeypatch) -> None:
    requests: list[tuple[str, str, dict[str, str], Any]] = []
    responses: dict[str, dict[str, Any]] = {
        "/api/oauth/usage?cedar_ember=1&skip_spend=1": {
            "five_hour": {"utilization": 100},
            "cedar_ember": {
                "eligible": True,
                "next_grant_id": "grant_1",
                "grants": [
                    {"id": "grant_0", "resets_left": 0, "usable_now": False},
                    {"id": "grant_1", "resets_left": 2, "usable_now": True},
                ],
            },
        },
        "/api/oauth/profile": {"organization": {"uuid": "org-uuid"}},
        "/api/organizations/org-uuid/reset_rate_limits": {
            "result": "reset",
            "resets_left": 1,
        },
    }

    def fake_read_json(request):
        path = request.full_url.removeprefix("https://claude.example.test")
        body = json.loads(request.data) if request.data else None
        requests.append(
            (request.get_method(), path, dict(request.header_items()), body)
        )
        return responses[path]

    monkeypatch.setattr(claude_recovery, "_read_json", fake_read_json)
    client = HttpClaudeResetClient("https://claude.example.test/")

    found = ClaudeResetGrant(organization_uuid="org-uuid", grant_id="grant_1")
    assert await client.claim("tok", found, request_id="req-1") == "reset"
    method, path, headers, body = requests[-1]
    assert (method, path, body) == (
        "POST",
        "/api/organizations/org-uuid/reset_rate_limits",
        {"program": "cedar_ember", "grant_id": "grant_1", "request_id": "req-1"},
    )
    assert headers["Authorization"] == "Bearer tok"
    assert headers["User-agent"].startswith("claude-cli/")


@pytest.mark.asyncio
async def test_http_client_reads_usage_windows_and_resets(monkeypatch) -> None:
    responses: dict[str, dict[str, Any]] = {
        "/api/oauth/usage?cedar_ember=1&skip_spend=1": {
            "five_hour": None,
            "seven_day": {
                "utilization": 19.0,
                "resets_at": "2099-11-22T03:00:00.274222+00:00",
            },
            "cedar_ember": {
                "eligible": True,
                "grants": [
                    {
                        "id": "launch",
                        "label": "New model launch: one Fable reset",
                        "clears": ["seven_day_overage_included"],
                        "resets_left": 1,
                        "ends_at": "2027-03-09T07:59:00+00:00",
                        "usable_now": True,
                    },
                    {
                        "id": "spent",
                        "label": "Spent",
                        "resets_left": 0,
                        "usable_now": False,
                    },
                    {
                        "id": "monthly",
                        "label": "One full limit reset (November 2026)",
                        "clears": ["seven_day", "seven_day_overage_included"],
                        "resets_left": 1,
                        "ends_at": "2026-12-10T22:00:00+00:00",
                        "usable_now": False,
                    },
                ],
            },
        },
    }
    reads: list[str] = []
    refuse = False

    def read(request):
        reads.append(request.full_url)
        if refuse:
            raise RuntimeError("Claude is limiting how often this account can be read.")
        return responses[request.full_url.removeprefix("https://claude.example.test")]

    monkeypatch.setattr(claude_recovery, "_read_json", read)

    async def profile_account(token):  # noqa: ANN001, ANN202
        return {"plan": "Ultra", "workspace_id": "org-me", "workspace_name": "Personal"}

    monkeypatch.setattr(claude_recovery, "profile_account", profile_account)
    client = HttpClaudeResetClient("https://claude.example.test")

    usage = await client.subscription_usage("tok")
    assert usage is not None
    assert [(w.label, w.utilization) for w in usage.windows] == [("Weekly", 0.19)]
    # The label follows the plan the usage is measured against.
    assert usage.account == {
        "plan": "Ultra",
        "workspace_id": "org-me",
        "workspace_name": "Personal",
    }
    assert [(r.id, r.label, r.usable) for r in await client.resets("tok")] == [
        ("monthly", "Weekly reset", False),
        ("launch", "Fable reset", True),
    ]
    # One report serves both reads.
    assert len(reads) == 1
    # A refused read falls back to the last report.
    monkeypatch.setattr(claude_recovery, "_REPORT_FRESH_SECONDS", 0)
    refuse = True
    assert [r.id for r in await client.resets("tok")] == ["monthly", "launch"]
    # Without a report to fall back on, the refusal is the answer.
    with pytest.raises(RuntimeError, match="limiting"):
        await client.resets("other")
