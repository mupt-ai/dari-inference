"""Public session routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.application import (
    SessionAccessError,
    SessionNotFoundError,
    SessionService,
)
from agent_host.contracts import SessionResponseBody
from app.dependencies import get_db_session, get_principal_id, get_session_service
from app.routes.v1.sessions.translation import build_session_response

router = APIRouter(prefix="/sessions", tags=["sessions"])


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
