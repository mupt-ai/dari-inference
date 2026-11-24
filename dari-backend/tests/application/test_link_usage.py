"""Dari Link requests record their usage rows, which the routing service reads."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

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
async def test_link_requests_record_their_usage_once(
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
