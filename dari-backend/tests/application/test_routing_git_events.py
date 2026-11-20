from __future__ import annotations

from sqlalchemy import select

from agent_host.contracts import RoutingGitEventIngest
from agent_host.db import RoutingGitEvent

from routing_logs_test_support import (
    LogEnv,
    env_payload,
    log_env as log_env,
)

EVENTS = [
    RoutingGitEventIngest(
        kind="push", repository="acme/web", branch="fix-login", ordinal=3
    ),
    RoutingGitEventIngest(
        kind="opened",
        repository="acme/web",
        number=7,
        title="Fix login",
        branch="fix-login",
        ordinal=3,
    ),
]


async def _events(log_env: LogEnv) -> list[RoutingGitEvent]:
    rows = await log_env.session.execute(
        select(RoutingGitEvent).order_by(RoutingGitEvent.kind)
    )
    return list(rows.scalars().all())


async def test_record_request_stores_its_git_events(log_env: LogEnv) -> None:
    result = await log_env.service.record_request(
        log_env.session,
        env_payload(
            log_env,
            source_protocol="anthropic_messages",
            agent_session_id="hconv_a",
            git_events=EVENTS,
        ),
    )

    events = await _events(log_env)
    assert [
        (e.routing_request_id, e.agent_session_id, e.kind, e.number, e.branch)
        for e in events
    ] == [
        (result.id, "hconv_a", "opened", 7, "fix-login"),
        (result.id, "hconv_a", "push", None, "fix-login"),
    ]


async def test_a_request_outside_an_agent_session_keeps_no_git_events(
    log_env: LogEnv,
) -> None:
    await log_env.service.record_request(
        log_env.session, env_payload(log_env, git_events=EVENTS)
    )

    assert await _events(log_env) == []


async def test_a_zdr_request_keeps_no_git_events(log_env: LogEnv) -> None:
    await log_env.service.record_request(
        log_env.session,
        env_payload(
            log_env,
            zdr=True,
            source_protocol="anthropic_messages",
            agent_session_id="hconv_a",
            git_events=EVENTS,
        ),
    )

    assert await _events(log_env) == []
