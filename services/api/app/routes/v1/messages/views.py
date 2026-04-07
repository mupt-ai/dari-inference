"""Public message routes, including async, sync, and SSE surfaces."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.application import (
    MessageService,
    MessageWaitTimeoutError,
    SessionAccessError,
    SessionNotFoundError,
)
from agent_host.contracts import CreateMessagePayload, MessageResponseBody
from agent_host.execution import VersionedMessageProcessor
from app.dependencies import (
    get_app_settings,
    get_db_session,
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

    await start_or_signal_session_workflow(
        temporal_client,
        settings=settings,
        session_id=session_id,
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
