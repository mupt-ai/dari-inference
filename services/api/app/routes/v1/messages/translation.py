"""Route-local translation helpers for message resources."""

from __future__ import annotations

from agent_host.contracts import MessageResponse, MessageResponseBody


def build_message_response(message: MessageResponse) -> MessageResponseBody:
    """Convert an application message record into the public response body."""
    return MessageResponseBody(
        id=message.id,
        session_id=message.session_id,
        sequence_number=message.sequence_number,
        parts=message.parts,
        metadata=message.metadata,
        status=message.status,
        attempt=message.attempt,
        output=message.output,
        created_at=message.created_at,
        completed_at=message.completed_at,
    )
