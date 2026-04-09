"""Public read-only message routes."""

from __future__ import annotations

import asyncio
import json

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from starlette.responses import StreamingResponse

from agent_host.application import (
    MessageNotFoundError,
    MessageService,
    SessionAccessError,
    SessionNotFoundError,
)
from agent_host.contracts import MessageResponseBody, MessagesResponseBody
from agent_host.domain import MessageStatus
from app.dependencies import (
    get_db_session,
    get_db_session_factory,
    get_message_service,
    get_principal_id,
)
from app.routes.v1.messages.translation import build_message_response

router = APIRouter(tags=["messages"])
STREAM_POLL_INTERVAL_SECONDS = 0.25


@router.get(
    "/sessions/{session_id}/messages",
    response_model=MessagesResponseBody,
)
async def list_messages(
    session_id: str,
    principal_id: str = Depends(get_principal_id),
    session: AsyncSession = Depends(get_db_session),
    message_service: MessageService = Depends(get_message_service),
) -> MessagesResponseBody:
    """Return all durable messages for a session."""
    try:
        records = await message_service.list_messages(
            session,
            session_id=session_id,
            principal_id=principal_id,
        )
    except SessionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except SessionAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc

    return MessagesResponseBody(
        messages=[build_message_response(record) for record in records]
    )


@router.get(
    "/sessions/{session_id}/messages/{message_id}",
    response_model=MessageResponseBody,
)
async def get_message(
    session_id: str,
    message_id: str,
    principal_id: str = Depends(get_principal_id),
    session: AsyncSession = Depends(get_db_session),
    message_service: MessageService = Depends(get_message_service),
) -> MessageResponseBody:
    """Return one durable message resource for the session."""
    try:
        record = await message_service.get_message(
            session,
            session_id=session_id,
            message_id=message_id,
            principal_id=principal_id,
        )
    except SessionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except SessionAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except MessageNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    return build_message_response(record)


@router.get("/sessions/{session_id}/messages/{message_id}/events")
async def stream_message_events(
    session_id: str,
    message_id: str,
    request: Request,
    principal_id: str = Depends(get_principal_id),
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_db_session_factory),
    message_service: MessageService = Depends(get_message_service),
) -> StreamingResponse:
    """Stream persisted message events over Server-Sent Events."""
    try:
        async with session_factory() as session:
            await message_service.get_message(
                session,
                session_id=session_id,
                message_id=message_id,
                principal_id=principal_id,
            )
    except SessionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except SessionAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except MessageNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    starting_sequence = _parse_last_event_id(request.headers.get("Last-Event-ID"))

    async def event_stream():
        next_sequence = starting_sequence
        while True:
            if await request.is_disconnected():
                break

            async with session_factory() as session:
                snapshot = await message_service.get_message_event_snapshot(
                    session,
                    session_id=session_id,
                    message_id=message_id,
                    principal_id=principal_id,
                    after_sequence=next_sequence,
                )

            saw_terminal = False
            for event in snapshot.events:
                next_sequence = event.sequence_number
                yield _format_sse_event(
                    event_id=event.event_id,
                    event_type=event.event_type,
                    data=event.data,
                )
                if event.event_type in {"message.completed", "message.failed"}:
                    saw_terminal = True

            if saw_terminal:
                break

            if snapshot.status in {MessageStatus.COMPLETED, MessageStatus.FAILED}:
                break

            await asyncio.sleep(STREAM_POLL_INTERVAL_SECONDS)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache"},
    )


def _parse_last_event_id(last_event_id: str | None) -> int:
    if not last_event_id or not last_event_id.startswith("evt_"):
        return 0
    try:
        return int(last_event_id.removeprefix("evt_"))
    except ValueError:
        return 0


def _format_sse_event(
    *, event_id: str, event_type: str, data: dict[str, object]
) -> str:
    payload = json.dumps(data, separators=(",", ":"))
    return f"id: {event_id}\nevent: {event_type}\ndata: {payload}\n\n"
