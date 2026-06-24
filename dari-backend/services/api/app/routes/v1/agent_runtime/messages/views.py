"""Public read-only message routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.application import (
    MessageNotFoundError,
    MessageService,
    SessionAccessError,
    SessionNotFoundError,
)
from agent_host.contracts import MessageResponseBody, MessagesResponseBody
from app.dependencies import (
    get_db_session,
    get_message_service,
    get_principal_id,
)

router = APIRouter(tags=["messages"], include_in_schema=False)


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
        messages=[
            MessageResponseBody.model_validate(record, from_attributes=True)
            for record in records
        ]
    )


@router.get(
    "/messages/{message_id}",
    response_model=MessageResponseBody,
)
async def get_message(
    message_id: str,
    principal_id: str = Depends(get_principal_id),
    session: AsyncSession = Depends(get_db_session),
    message_service: MessageService = Depends(get_message_service),
) -> MessageResponseBody:
    """Return one durable message resource by ID."""
    try:
        record = await message_service.get_message(
            session,
            message_id=message_id,
            principal_id=principal_id,
        )
    except SessionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except SessionAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except MessageNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    return MessageResponseBody.model_validate(record, from_attributes=True)
