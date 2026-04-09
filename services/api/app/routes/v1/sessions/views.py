"""Public session routes."""

from __future__ import annotations

import asyncio
import json
import logging

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from starlette.responses import StreamingResponse

from agent_host.application import (
    FileAccessError,
    FileNotFoundError,
    MessageService,
    SessionAccessError,
    SessionNotFoundError,
    SessionService,
)
from agent_host.contracts import (
    SendSessionEventsPayload,
    SessionEventResponseBody,
    SessionEventsResponseBody,
    SessionResponseBody,
    UserMessageEventRequest,
)
from agent_host.domain import SessionStatus
from app.dependencies import (
    get_app_settings,
    get_db_session,
    get_db_session_factory,
    get_message_service,
    get_principal_id,
    get_session_service,
    get_temporal_client,
)
from app.routes.v1.sessions.translation import (
    build_session_event_response,
    build_session_events_response,
    build_session_response,
)
from app.settings import Settings
from app.temporal import (
    TemporalClientLike,
    TemporalNotConfiguredError,
    require_temporal_client,
    start_or_signal_session_workflow,
)

router = APIRouter(prefix="/sessions", tags=["sessions"])
STREAM_POLL_INTERVAL_SECONDS = 0.25
logger = logging.getLogger("dari.api.sessions")


@router.get(
    "/{session_id}",
    response_model=SessionResponseBody,
)
async def get_session(
    session_id: str,
    principal_id: str = Depends(get_principal_id),
    session: AsyncSession = Depends(get_db_session),
    session_service: SessionService = Depends(get_session_service),
) -> SessionResponseBody:
    """Return the canonical stored session record."""
    try:
        record = await session_service.get_session(
            session,
            session_id,
            principal_id=principal_id,
        )
    except SessionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except SessionAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc

    return build_session_response(record)


@router.post(
    "/{session_id}/events",
    response_model=SessionEventsResponseBody,
    status_code=status.HTTP_202_ACCEPTED,
)
async def send_session_events(
    session_id: str,
    payload: SendSessionEventsPayload,
    principal_id: str = Depends(get_principal_id),
    session: AsyncSession = Depends(get_db_session),
    message_service: MessageService = Depends(get_message_service),
    temporal_client: TemporalClientLike = Depends(get_temporal_client),
    settings: Settings = Depends(get_app_settings),
) -> SessionEventsResponseBody:
    """Append user-facing events to a durable session."""
    try:
        require_temporal_client(temporal_client)
        created = await message_service.send_session_events(
            session,
            session_id=session_id,
            principal_id=principal_id,
            events=[
                UserMessageEventRequest(
                    content=[block.model_dump() for block in event.content],
                    metadata=event.metadata,
                )
                for event in payload.events
            ],
        )
    except TemporalNotConfiguredError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except SessionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except SessionAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except FileAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    try:
        await start_or_signal_session_workflow(
            temporal_client,
            settings=settings,
            session_id=session_id,
        )
    except TemporalNotConfiguredError:
        raise
    except Exception:
        logger.exception(
            "session.events_workflow_wakeup_failed",
            extra={
                "session_id": session_id,
                "event_count": len(created),
                "temporal_task_queue": settings.temporal_task_queue,
            },
        )

    return build_session_events_response(created)


@router.get(
    "/{session_id}/events",
    response_model=SessionEventsResponseBody,
)
async def list_session_events(
    session_id: str,
    principal_id: str = Depends(get_principal_id),
    session: AsyncSession = Depends(get_db_session),
    message_service: MessageService = Depends(get_message_service),
) -> SessionEventsResponseBody:
    """Return the full persisted event history for a session."""
    try:
        events = await message_service.list_session_events(
            session,
            session_id=session_id,
            principal_id=principal_id,
        )
    except SessionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except SessionAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc

    return build_session_events_response(events)


@router.get("/{session_id}/stream")
async def stream_session_events(
    session_id: str,
    request: Request,
    principal_id: str = Depends(get_principal_id),
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_db_session_factory),
    message_service: MessageService = Depends(get_message_service),
) -> StreamingResponse:
    """Stream persisted session events over Server-Sent Events."""
    try:
        async with session_factory() as session:
            await message_service.get_session_event_snapshot(
                session,
                session_id=session_id,
                principal_id=principal_id,
            )
    except SessionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except SessionAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc

    starting_sequence = _parse_last_event_id(request.headers.get("Last-Event-ID"))

    async def event_stream():
        next_sequence = starting_sequence
        while True:
            if await request.is_disconnected():
                break

            async with session_factory() as session:
                snapshot = await message_service.get_session_event_snapshot(
                    session,
                    session_id=session_id,
                    principal_id=principal_id,
                    after_sequence=next_sequence,
                )

            saw_terminal = False
            for event in snapshot.events:
                next_sequence = event.sequence_number
                yield _format_sse_event(build_session_event_response(event))
                if event.event_type in {
                    "session.status_idle",
                    "session.status_terminated",
                }:
                    saw_terminal = True

            if saw_terminal:
                break

            if snapshot.status in {SessionStatus.IDLE, SessionStatus.TERMINATED}:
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


def _format_sse_event(event: SessionEventResponseBody) -> str:
    payload = json.dumps(event.model_dump(mode="json"), separators=(",", ":"))
    return f"id: {event.id}\nevent: {event.type}\ndata: {payload}\n\n"
