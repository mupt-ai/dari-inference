"""Public session batch routes."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.application import (
    SessionBatchAccessError,
    SessionBatchNotFoundError,
    SessionBatchService,
)
from agent_host.contracts import (
    CreateSessionBatchPayload,
    CreateSessionBatchResponseBody,
    SessionBatchResponseBody,
)
from app.dependencies import (
    get_app_settings,
    get_api_key_user_id,
    get_db_session,
    get_principal_id,
    get_session_batch_service,
    get_temporal_client,
)
from app.settings import Settings
from app.temporal import (
    TemporalClientLike,
    TemporalNotConfiguredError,
    require_temporal_client,
    start_or_signal_session_workflow,
)

router = APIRouter(prefix="/session-batches", tags=["session-batches"])
logger = logging.getLogger("dari.api.session_batches")


@router.post(
    "",
    response_model=CreateSessionBatchResponseBody,
    status_code=status.HTTP_201_CREATED,
)
async def create_session_batch(
    payload: CreateSessionBatchPayload,
    principal_id: str = Depends(get_principal_id),
    user_id: str = Depends(get_api_key_user_id),
    session: AsyncSession = Depends(get_db_session),
    batch_service: SessionBatchService = Depends(get_session_batch_service),
    temporal_client: TemporalClientLike = Depends(get_temporal_client),
    settings: Settings = Depends(get_app_settings),
) -> CreateSessionBatchResponseBody:
    """Create many sessions and enqueue one initial message for each."""
    try:
        require_temporal_client(temporal_client)
        result = await batch_service.create_batch(
            session,
            payload,
            principal_id=principal_id,
            user_id=user_id,
        )
    except TemporalNotConfiguredError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    for session_id in result.sessions_to_start:
        try:
            await start_or_signal_session_workflow(
                temporal_client,
                settings=settings,
                session_id=session_id,
            )
        except Exception:
            logger.exception(
                "session_batch.workflow_wakeup_failed",
                extra={
                    "batch_id": result.response.batch_id,
                    "session_id": session_id,
                    "temporal_task_queue": settings.temporal_task_queue,
                },
            )
    return result.response


@router.get("/{batch_id}", response_model=SessionBatchResponseBody)
async def get_session_batch(
    batch_id: str,
    principal_id: str = Depends(get_principal_id),
    session: AsyncSession = Depends(get_db_session),
    batch_service: SessionBatchService = Depends(get_session_batch_service),
) -> SessionBatchResponseBody:
    """Return aggregate and per-session status for one batch."""
    try:
        return await batch_service.get_batch(
            session,
            batch_id,
            principal_id=principal_id,
        )
    except SessionBatchNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except SessionBatchAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
