"""Public message routes, including async, sync, and fetch surfaces."""

from __future__ import annotations

import asyncio
import json
import logging

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from starlette.responses import StreamingResponse

from agent_host.application import (
    MessageNotFoundError,
    MessageService,
    MessageWaitTimeoutError,
    SessionAccessError,
    SessionNotFoundError,
)
from agent_host.contracts import CreateMessagePayload, MessageResponseBody
from agent_host.domain import MessageStatus
from agent_host.execution import VersionedMessageProcessor
from app.dependencies import (
    get_app_settings,
    get_db_session,
    get_db_session_factory,
    get_message_processor,
    get_message_service,
    get_principal_id,
    get_temporal_client,
)
from app.routes.v1.messages.translation import build_message_response
from app.settings import Settings
from app.temporal import (
    TemporalClientLike,
    TemporalNotConfiguredError,
    require_temporal_client,
    start_or_signal_session_workflow,
)

logger = logging.getLogger("dari.api.messages")
router = APIRouter(tags=["messages"])


@router.post(
    "/sessions/{session_id}/messages",
    response_model=MessageResponseBody,
    status_code=status.HTTP_202_ACCEPTED,
)
async def create_message(
    session_id: str,
    payload: CreateMessagePayload,
    principal_id: str = Depends(get_principal_id),
    session: AsyncSession = Depends(get_db_session),
    message_service: MessageService = Depends(get_message_service),
    temporal_client: TemporalClientLike = Depends(get_temporal_client),
    settings: Settings = Depends(get_app_settings),
) -> MessageResponseBody:
    """Append an async message to a durable session."""
    try:
        require_temporal_client(temporal_client)
        created = await message_service.enqueue_message(
            session,
            session_id=session_id,
            principal_id=principal_id,
            parts=[part.model_dump() for part in payload.parts],
            metadata=payload.metadata,
        )
    except TemporalNotConfiguredError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except SessionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except SessionAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc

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
            "message.session_workflow_wakeup_failed",
            extra={
                "session_id": session_id,
                "message_id": created.id,
                "temporal_task_queue": settings.temporal_task_queue,
            },
        )

    return build_message_response(created)


@router.post(
    "/sessions/{session_id}/messages/sync",
    response_model=MessageResponseBody,
)
async def send_message_sync(
    session_id: str,
    payload: CreateMessagePayload,
    principal_id: str = Depends(get_principal_id),
    session: AsyncSession = Depends(get_db_session),
    message_service: MessageService = Depends(get_message_service),
    message_processor: VersionedMessageProcessor = Depends(get_message_processor),
) -> MessageResponseBody:
    """Send a message and wait for the terminal stored message record inline."""
    try:
        record = await message_service.send_message_sync(
            session,
            session_id=session_id,
            principal_id=principal_id,
            parts=[part.model_dump() for part in payload.parts],
            metadata=payload.metadata,
            processor=message_processor,
        )
    except SessionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except SessionAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except MessageWaitTimeoutError as exc:
        raise HTTPException(status_code=504, detail=str(exc)) from exc

    return build_message_response(record)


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
                events = await message_service.list_message_events(
                    session,
                    session_id=session_id,
                    message_id=message_id,
                    principal_id=principal_id,
                    after_sequence=next_sequence,
                )
                record = await message_service.get_message(
                    session,
                    session_id=session_id,
                    message_id=message_id,
                    principal_id=principal_id,
                )

            saw_terminal = False
            for event in events:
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

            if record.status in {MessageStatus.COMPLETED, MessageStatus.FAILED}:
                break

            await asyncio.sleep(0.05)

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
