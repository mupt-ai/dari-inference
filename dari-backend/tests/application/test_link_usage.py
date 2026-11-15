"""A Dari Link app reads back what its grant's requests used."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
import hashlib

import pytest
from sqlalchemy import select

from agent_host.application.link import LinkGrantError, link_usage
from agent_host.contracts import RoutingRequestLinkIngest
from agent_host.db import LinkApp, LinkGrant, LinkToken, LinkUsage
from routing_logs_test_support import (
    LogEnv,
    env_payload,
    log_env as log_env,  # noqa: F401
)

RECEIVED_AT = datetime(2026, 11, 13, 12, tzinfo=UTC)
ACCESS_TOKEN = "dlk_at_usage"
CHILD_TOKEN = "dlk_ct_usage"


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
    expires_at = datetime.now(tz=UTC) + timedelta(hours=1)
    for token, kind in ((ACCESS_TOKEN, "access"), (CHILD_TOKEN, "child")):
        env.session.add(
            LinkToken(
                token_hash=hashlib.sha256(token.encode()).hexdigest(),
                grant_id="lgr_usage",
                kind=kind,
                expires_at=expires_at,
                pins=(
                    [{"model": "openai/gpt-5.5", "thinking": None}]
                    if kind == "child"
                    else None
                ),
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
async def test_link_requests_are_recorded_and_read_back_by_tag_and_time(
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

    everything = await link_usage(
        log_env.session, ACCESS_TOKEN, tags={}, since=None, until=None
    )
    assert everything is not None
    assert everything.totals.requests == 3
    assert everything.totals.errors == 1
    assert everything.by_tag is None
    assert everything.totals.input_tokens == sum(row.input_tokens for row in rows)
    assert everything.totals.cache_read_tokens == sum(
        row.cache_read_tokens for row in rows
    )
    assert [(entry.thinking, entry.requests) for entry in everything.by_model] == [
        ("high", 2),
        ("budget:8000", 1),
    ]

    run1 = await link_usage(
        log_env.session, ACCESS_TOKEN, tags={"run": "r1"}, since=None, until=None
    )
    assert run1 is not None and run1.totals.requests == 2
    by_run = await link_usage(
        log_env.session,
        ACCESS_TOKEN,
        tags={},
        since=None,
        until=None,
        group_by_tag="trial",
    )
    assert by_run is not None and by_run.by_tag is not None
    assert [(e.value, e.requests, e.errors) for e in by_run.by_tag] == [
        (None, 1, 0),
        ("1", 1, 0),
        ("2", 1, 1),
    ]
    trial2 = await link_usage(
        log_env.session,
        ACCESS_TOKEN,
        tags={"run": "r1", "trial": "2"},
        since=None,
        until=None,
    )
    assert trial2 is not None and trial2.totals.requests == 1
    later = await link_usage(
        log_env.session,
        ACCESS_TOKEN,
        tags={},
        since=RECEIVED_AT + timedelta(minutes=30),
        until=None,
    )
    assert later is not None and later.totals.requests == 1
    earlier = await link_usage(
        log_env.session,
        ACCESS_TOKEN,
        tags={},
        since=None,
        until=RECEIVED_AT + timedelta(minutes=30),
    )
    assert earlier is not None and earlier.totals.requests == 2

    assert (
        await link_usage(
            log_env.session, "dlk_at_unknown", tags={}, since=None, until=None
        )
        is None
    )
    with pytest.raises(LinkGrantError) as refused:
        await link_usage(log_env.session, CHILD_TOKEN, tags={}, since=None, until=None)
    assert refused.value.code == "permission_denied"
