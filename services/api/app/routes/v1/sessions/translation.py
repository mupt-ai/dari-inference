"""Session response translation helpers."""

from __future__ import annotations

from agent_host.contracts import (
    SessionEventRecord,
    SessionEventResponseBody,
    SessionEventsResponseBody,
    SessionResponse,
    SessionResponseBody,
)


def build_session_response(session: SessionResponse) -> SessionResponseBody:
    """Translate an application-layer session resource into HTTP transport."""
    return SessionResponseBody(
        id=session.id,
        agent_id=session.agent_id,
        version_id=session.version_id,
        storage_binding_id=session.storage_binding_id,
        status=session.status,
        last_message_id=session.last_message_id,
        last_message_status=session.last_message_status,
        created_at=session.created_at,
    )


def build_session_event_response(event: SessionEventRecord) -> SessionEventResponseBody:
    """Translate one session event into HTTP transport."""
    return SessionEventResponseBody(
        id=event.event_id,
        session_id=event.session_id,
        message_id=event.message_id,
        type=event.event_type,
        data=event.data,
        created_at=event.created_at,
    )


def build_session_events_response(
    events: list[SessionEventRecord],
) -> SessionEventsResponseBody:
    """Translate a session event list into HTTP transport."""
    return SessionEventsResponseBody(
        events=[build_session_event_response(event) for event in events]
    )
