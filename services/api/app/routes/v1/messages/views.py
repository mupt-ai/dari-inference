"""Public message routes, including async, sync, and fetch surfaces."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.application import (
    MessageNotFoundError,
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
