"""Dari Link requests are recorded, and their rows read back for the gateway
to total and to hold a grant to its budget."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from agent_host.application.link import link_grant_budget_uses, link_usage_records
from agent_host.contracts import RoutingRequestLinkIngest
from agent_host.db import LinkApp, LinkGrant, LinkUsage
from routing_logs_test_support import (
    LogEnv,
    env_payload,
    log_env as log_env,  # noqa: F401
)

RECEIVED_AT = datetime(2026, 11, 13, 12, tzinfo=UTC)


async def _grant(env: LogEnv) -> str:
    env.session.add(
        LinkApp(
            id="lnk_usage", name="Bench", redirect_uris=["https://bench.example/cb"]
        )
    )
    env.session.add(
        LinkGrant(
            id="lgr_usage",
            app_id="lnk_usage",
            user_id=env.user_id,
            organization_id=env.organization_id,
            credential_ids=["cred_1"],
        )
    )
    await env.session.commit()
    return "lgr_usage"


async def _record(
    env: LogEnv,
    request_id: str,
    *,
    tags: dict[str, str],
    thinking: str | None,
    received_at: datetime = RECEIVED_AT,
    link: bool = True,
    status: str = "completed",
) -> None:
    report = env_payload(
        env,
        request_id=request_id,
        received_at=received_at,
        completed_at=received_at + timedelta(seconds=2),
    )
    if link:
        report = report.model_copy(
            update={
                "status": status,
                "api_key_id": None,
                "link": RoutingRequestLinkIngest(
                    grant_id="lgr_usage", thinking=thinking, tags=tags
                ),
            }
        )
    await env.service.record_request(env.session, report)


@pytest.mark.asyncio
async def test_link_requests_are_recorded_and_read_back_by_time_and_request(
    log_env: LogEnv,
) -> None:
    await _grant(log_env)
    await _record(log_env, "u-1", tags={"run": "r1", "trial": "1"}, thinking="high")
    # A request the provider failed counts, as an error too.
    await _record(
        log_env,
        "u-2",
        tags={"run": "r1", "trial": "2"},
        thinking="high",
        status="provider_error",
    )
    await _record(
        log_env,
        "u-3",
        tags={"run": "r2"},
        thinking="budget:8000",
        received_at=RECEIVED_AT + timedelta(hours=1),
    )
    # A replayed report records its usage once; a request without a grant none.
    await _record(log_env, "u-1", tags={"run": "r1", "trial": "1"}, thinking="high")
    await _record(log_env, "plain", tags={}, thinking=None, link=False)

    rows = (await log_env.session.scalars(select(LinkUsage))).all()
    assert len(rows) == 3
    one = next(row for row in rows if row.tags.get("trial") == "1")
    assert one.grant_id == "lgr_usage"
    assert one.model == "anthropic/claude-fable-5"
    assert one.input_tokens > 0 and one.output_tokens > 0

    async def records(**query):
        options = {"since": None, "until": None, "request_id": None} | query
        return await link_usage_records(
            log_env.session, grant_id="lgr_usage", **options
        )

    everything = await records()
    assert {
        (row.tags.get("trial"), row.thinking, status) for row, status in everything
    } == {
        ("1", "high", "completed"),
        ("2", "high", "provider_error"),
        (None, "budget:8000", "completed"),
    }
    later = await records(since=RECEIVED_AT + timedelta(minutes=30))
    assert [row.tags for row, _ in later] == [{"run": "r2"}]
    earlier = await records(until=RECEIVED_AT + timedelta(minutes=30))
    assert len(earlier) == 2
    [(only, status)] = await records(request_id="u-2")
    assert only.tags == {"run": "r1", "trial": "2"}
    assert status == "provider_error"
    assert await records(request_id="plain") == []

    # A budget counts every token of each request received after `since`.
    uses = await link_grant_budget_uses(
        log_env.session, grant_id="lgr_usage", since=RECEIVED_AT
    )
    assert uses == [
        (
            RECEIVED_AT + timedelta(hours=1),
            one.input_tokens
            + one.output_tokens
            + one.cache_read_tokens
            + one.cache_write_tokens,
        )
    ]
    assert (
        len(
            await link_grant_budget_uses(
                log_env.session,
                grant_id="lgr_usage",
                since=RECEIVED_AT - timedelta(seconds=1),
            )
        )
        == 3
    )
    assert (
        await link_usage_records(
            log_env.session,
            grant_id="lgr_other",
            since=None,
            until=None,
            request_id=None,
        )
        == []
    )
