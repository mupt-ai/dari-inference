"""Session response translation helpers."""

from __future__ import annotations

from agent_host.contracts import (
    SessionEventRecord,
    SessionEventResponseBody,
    SessionEventsResponseBody,
)


def build_session_event_response(event: SessionEventRecord) -> SessionEventResponseBody:
    """Translate one session event into HTTP transport."""
    return SessionEventResponseBody(
        id=event.event_id,
        session_id=event.session_id,
        sequence_number=event.sequence_number,
        message_id=event.message_id,
        type=event.event_type,
        source=event.source,
        actor={"type": event.actor_type, "id": event.actor_id},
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
