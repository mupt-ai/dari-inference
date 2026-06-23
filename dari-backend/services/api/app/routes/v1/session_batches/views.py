"""Public session batch routes."""

from __future__ import annotations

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
    get_api_key_user_id,
    get_db_session,
    get_principal_id,
    get_session_batch_service,
)

router = APIRouter(
    prefix="/session-batches",
    tags=["session-batches"],
    include_in_schema=False,
)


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
) -> CreateSessionBatchResponseBody:
    """Create many sessions and enqueue one initial message for each."""
    try:
        result = await batch_service.create_batch(
            session,
            payload,
            principal_id=principal_id,
            user_id=user_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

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
