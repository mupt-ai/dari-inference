"""Session response translation helpers."""

from __future__ import annotations

from agent_host.contracts import SessionResponse, SessionResponseBody


def build_session_response(session: SessionResponse) -> SessionResponseBody:
    """Translate an application-layer session resource into HTTP transport."""
    return SessionResponseBody(
        id=session.id,
        agent_id=session.agent_id,
        version_id=session.version_id,
        last_message_id=session.last_message_id,
        last_message_status=session.last_message_status,
        created_at=session.created_at,
    )
