"""Public session routes."""

from __future__ import annotations

import asyncio
import logging

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from starlette.responses import StreamingResponse

from agent_host.application import (
    AgentDeletedError,
    FileAccessError,
    FileNotFoundError,
    MessageNotFoundError,
    MessageService,
    OrganizationCreditExhaustedError,
    SessionAccessError,
    SessionNotFoundError,
    ToolResultConflictError,
    SessionService,
)
from agent_host.contracts import (
    ExternalToolResultSignal,
    SendSessionEventsPayload,
    SessionEventsResponseBody,
    SessionResponseBody,
    ToolResultEventRequest,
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
from app.routes.v1._sse import (
    STREAM_POLL_INTERVAL_SECONDS,
    _format_sse_event,
    _parse_last_event_id,
)
from app.routes.v1.sessions.translation import (
    build_session_event_response,
    build_session_events_response,
)
from app.settings import Settings
from app.temporal import (
    TemporalClientLike,
    TemporalNotConfiguredError,
    require_temporal_client,
    signal_external_tool_result,
    start_or_signal_session_workflow,
)

router = APIRouter(prefix="/sessions", tags=["sessions"])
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

    return record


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
    event_types = {event.type for event in payload.events}
    if len(event_types) != 1:
        raise HTTPException(
            status_code=400, detail="Event batches must contain one type."
        )
    event_type = next(iter(event_types))
    should_signal_tool_result = False
    tool_result_signal: ExternalToolResultSignal | None = None
    try:
        require_temporal_client(temporal_client)
        if event_type == "user.message":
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
                    if event.type == "user.message"
                ],
            )
        else:
            if len(payload.events) != 1:
                raise HTTPException(
                    status_code=400,
                    detail="tool.result batches must contain exactly one event.",
                )
            submitted_payload = payload.events[0]
            submitted = ToolResultEventRequest(
                message_id=submitted_payload.message_id,
                tool_call_id=submitted_payload.tool_call_id,
                result=submitted_payload.result,
                is_error=submitted_payload.is_error,
            )
            (
                created,
                should_signal_tool_result,
            ) = await message_service.submit_tool_result_event(
                session,
                session_id=session_id,
                principal_id=principal_id,
                event=submitted,
            )
            tool_result_signal = ExternalToolResultSignal(
                session_id=session_id,
                message_id=submitted.message_id,
                tool_call_id=submitted.tool_call_id,
                result=submitted.result,
                is_error=submitted.is_error,
            )
    except TemporalNotConfiguredError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except SessionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except SessionAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except AgentDeletedError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except OrganizationCreditExhaustedError as exc:
        raise HTTPException(status_code=402, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except FileAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except MessageNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ToolResultConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    try:
        if should_signal_tool_result and tool_result_signal is not None:
            await signal_external_tool_result(
                temporal_client,
                session_id=session_id,
                signal=tool_result_signal,
            )
        elif event_type == "user.message":
            await start_or_signal_session_workflow(
                temporal_client,
                settings=settings,
                session_id=session_id,
            )
    except TemporalNotConfiguredError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception(
            "session.events_workflow_wakeup_failed",
            extra={
                "session_id": session_id,
                "event_count": len(created),
                "temporal_task_queue": settings.temporal_task_queue,
            },
        )
        if event_type == "tool.result":
            raise HTTPException(
                status_code=503,
                detail="Failed to signal session workflow with tool result.",
            ) from exc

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
                response = build_session_event_response(event)
                yield _format_sse_event(
                    event_id=response.id,
                    event_type=response.type,
                    data=response.model_dump(mode="json"),
                )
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
