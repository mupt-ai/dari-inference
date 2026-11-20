"""Rows for the git events Activity links agent sessions to pull requests by."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime

from agent_host.contracts.routing_api import RoutingGitEventIngest
from agent_host.db.models import RoutingGitEvent
from agent_host.domain import generate_prefixed_id


def git_event_rows(
    events: Iterable[RoutingGitEventIngest],
    *,
    organization_id: str,
    routing_request_id: str | None,
    source_protocol: str,
    agent_session_id: str,
    occurred_at: datetime,
) -> list[RoutingGitEvent]:
    """One session's events, filed on the step that showed them, if any."""
    return [
        RoutingGitEvent(
            id=generate_prefixed_id("rge"),
            organization_id=organization_id,
            routing_request_id=routing_request_id,
            source_protocol=source_protocol,
            agent_session_id=agent_session_id,
            occurred_at=occurred_at,
            ordinal=event.ordinal,
            kind=event.kind,
            repository=event.repository,
            number=event.number,
            title=event.title,
            branch=event.branch,
            commit_sha=event.commit_sha,
        )
        for event in events
    ]
