"""Public session routes."""

from __future__ import annotations

import asyncio
import logging
import time

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from starlette.responses import Response, StreamingResponse

from agent_host.application import (
    AgentDeletedError,
    AgentNotFoundError,
    FileAccessError,
    FileNotFoundError,
    MessageNotFoundError,
    MessageService,
    OrganizationCreditExhaustedError,
    OrganizationNotFoundError,
    OrganizationOutstandingMessageLimitExceededError,
    SessionAccessError,
    SessionNotFoundError,
    ToolResultConflictError,
    SessionService,
    WorkspaceArchivePathError,
    WorkspaceArchiveService,
    WorkspaceArchiveUnavailableError,
)
from agent_host.contracts import (
    ExternalToolResultSignal,
    SessionTranscriptResponseBody,
    SendSessionEventResponseBody,
    SendSessionEventsPayload,
    SessionEventPostMessageSummaryBody,
    SessionEventsResponseBody,
    SessionResponseBody,
    SessionsResponseBody,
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
    get_workspace_archive_service,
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
STREAM_IDLE_TIMEOUT_SECONDS = 30.0


@router.get("", response_model=SessionsResponseBody)
async def list_sessions(
    request: Request,
    principal_id: str = Depends(get_principal_id),
    session: AsyncSession = Depends(get_db_session),
    session_service: SessionService = Depends(get_session_service),
) -> SessionsResponseBody:
    """List sessions, optionally exact-matching metadata query filters."""
    metadata_filters: dict[str, str] = {}
    for key, value in request.query_params.multi_items():
        if not key.startswith("metadata."):
            continue
        metadata_key = key.removeprefix("metadata.")
        if metadata_key in metadata_filters:
            raise HTTPException(
                status_code=400,
                detail=f"Duplicate metadata filter {metadata_key!r}.",
            )
        metadata_filters[metadata_key] = value
    try:
        records = await session_service.list_sessions(
            session,
            principal_id=principal_id,
            metadata_filters=metadata_filters,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return SessionsResponseBody(sessions=records)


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
    response_model=SendSessionEventResponseBody,
    status_code=status.HTTP_202_ACCEPTED,
)
async def send_session_events(
    session_id: str,
    payload: SendSessionEventsPayload,
    principal_id: str = Depends(get_principal_id),
    session: AsyncSession = Depends(get_db_session),
    message_service: MessageService = Depends(get_message_service),
    session_service: SessionService = Depends(get_session_service),
    temporal_client: TemporalClientLike = Depends(get_temporal_client),
    settings: Settings = Depends(get_app_settings),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> SendSessionEventResponseBody:
    """Append one user-facing event to a durable session."""
    return await append_session_event_and_wake_workflow(
        session_id=session_id,
        payload=payload,
        principal_id=principal_id,
        session=session,
        message_service=message_service,
        session_service=session_service,
        temporal_client=temporal_client,
        settings=settings,
        idempotency_key=idempotency_key,
    )


async def append_session_event_and_wake_workflow(
    *,
    session_id: str,
    payload: SendSessionEventsPayload,
    principal_id: str,
    session: AsyncSession,
    message_service: MessageService,
    session_service: SessionService,
    temporal_client: TemporalClientLike,
    settings: Settings,
    idempotency_key: str | None = None,
) -> SendSessionEventResponseBody:
    """Append one session event and wake the backing Temporal workflow."""
    event_type = payload.type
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
                        content=[block.model_dump() for block in payload.content],
                        metadata=payload.metadata,
                    )
                ],
                idempotency_key=idempotency_key,
            )
        else:
            submitted = ToolResultEventRequest(
                message_id=payload.message_id,
                tool_call_id=payload.tool_call_id,
                result=payload.result,
                is_error=payload.is_error,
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
    except (SessionNotFoundError, OrganizationNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except SessionAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except AgentDeletedError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except OrganizationCreditExhaustedError as exc:
        raise HTTPException(status_code=402, detail=str(exc)) from exc
    except OrganizationOutstandingMessageLimitExceededError as exc:
        raise HTTPException(
            status_code=429,
            detail={
                "code": "organization_outstanding_message_limit_exceeded",
                "message": str(exc),
                "limit": exc.limit,
                "outstanding": exc.outstanding,
            },
        ) from exc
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
        if event_type == "tool.result_submitted":
            raise HTTPException(
                status_code=503,
                detail="Failed to signal session workflow with tool result.",
            ) from exc

    response_event = build_session_event_response(created[0])
    session_body = await session_service.get_session(
        session,
        session_id,
        principal_id=principal_id,
    )
    message_summary = None
    if created[0].message_id is not None:
        message_record = await message_service.get_message(
            session,
            message_id=created[0].message_id,
            principal_id=principal_id,
        )
        message_summary = SessionEventPostMessageSummaryBody(
            id=message_record.id,
            status=message_record.status.value,
        )
    return SendSessionEventResponseBody(
        event=response_event,
        message=message_summary,
        session=session_body,
    )


@router.get("/{session_id}/workspace.zip")
async def download_session_workspace_archive(
    session_id: str,
    path: list[str] | None = Query(
        default=None,
        description=(
            "Workspace subdirectory to include. Repeat the query parameter to "
            "download multiple subdirectories. Omit to download all of /workspace."
        ),
    ),
    principal_id: str = Depends(get_principal_id),
    session: AsyncSession = Depends(get_db_session),
    workspace_archive_service: WorkspaceArchiveService = Depends(
        get_workspace_archive_service
    ),
) -> Response:
    """Download the current session /workspace contents as a zip file."""
    try:
        archive = await workspace_archive_service.create_workspace_archive(
            session,
            session_id=session_id,
            principal_id=principal_id,
            paths=path or [],
        )
    except SessionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except SessionAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except WorkspaceArchivePathError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except WorkspaceArchiveUnavailableError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    return Response(
        content=archive.data,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{archive.filename}"',
            "Content-Length": str(archive.size_bytes),
        },
    )


@router.get(
    "/{session_id}/transcript",
    response_model=SessionTranscriptResponseBody,
)
async def get_session_transcript(
    session_id: str,
    principal_id: str = Depends(get_principal_id),
    session: AsyncSession = Depends(get_db_session),
    session_service: SessionService = Depends(get_session_service),
) -> SessionTranscriptResponseBody:
    """Return a renderable transcript/timeline for a session."""
    try:
        return await session_service.get_session_transcript(
            session,
            session_id,
            principal_id=principal_id,
        )
    except (AgentNotFoundError, SessionNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except SessionAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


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
    replay_once: bool = False,
    principal_id: str = Depends(get_principal_id),
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_db_session_factory),
    message_service: MessageService = Depends(get_message_service),
) -> StreamingResponse:
    """Stream persisted session events over Server-Sent Events."""
    return await build_session_events_stream_response(
        session_id=session_id,
        request=request,
        principal_id=principal_id,
        session_factory=session_factory,
        message_service=message_service,
        replay_once=replay_once,
    )


async def build_session_events_stream_response(
    *,
    session_id: str,
    request: Request,
    principal_id: str,
    session_factory: async_sessionmaker[AsyncSession],
    message_service: MessageService,
    replay_once: bool = False,
) -> StreamingResponse:
    """Build an SSE response for persisted session events visible to a principal."""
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
        idle_since: float | None = None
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
            if snapshot.events or snapshot.status is not SessionStatus.IDLE:
                idle_since = None
            elif idle_since is None:
                idle_since = time.monotonic()

            for event in snapshot.events:
                next_sequence = event.sequence_number
                response = build_session_event_response(event)
                yield _format_sse_event(
                    event_id=response.id,
                    event_type=response.type,
                    data=response.model_dump(mode="json"),
                )
                if (
                    event.event_type == "session.status_changed"
                    and event.data.get("to") == SessionStatus.TERMINATED.value
                ):
                    saw_terminal = True

            if saw_terminal:
                break

            if snapshot.status is SessionStatus.TERMINATED:
                break

            if replay_once:
                break

            if (
                idle_since is not None
                and time.monotonic() - idle_since >= STREAM_IDLE_TIMEOUT_SECONDS
            ):
                break

            await asyncio.sleep(STREAM_POLL_INTERVAL_SECONDS)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache"},
    )
