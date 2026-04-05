"""Public message routes, including async, sync, and SSE surfaces."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agent_host.application import (
    MessageService,
    MessageWaitTimeoutError,
    SessionAccessError,
    SessionNotFoundError,
)
from agent_host.contracts import MessageResponseBody, SendMessagePayload
from agent_host.execution import OpenAIAgentsAdapter
from app.dependencies import (
    get_db_session,
    get_db_session_factory,
    get_message_service,
    get_principal_id,
)
from app.routes.v1.messages.translation import build_message_response

router = APIRouter(tags=["messages"])


@router.post(
    "/sessions/{session_id}/messages/sync",
    response_model=MessageResponseBody,
)
async def send_message_sync(
    session_id: str,
    message: SendMessagePayload,
    principal_id: str = Depends(get_principal_id),
    session: AsyncSession = Depends(get_db_session),
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_db_session_factory),
    message_service: MessageService = Depends(get_message_service),
) -> MessageResponseBody:
    """Send a message and wait for the terminal stored message record inline."""
    try:
        record = await message_service.send_message_sync(
            session,
            session_factory,
            session_id=session_id,
            principal_id=principal_id,
            parts=[part.model_dump() for part in message.parts],
            metadata=message.metadata or None,
            processor=OpenAIAgentsAdapter(session_factory),
        )
    except SessionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except SessionAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except MessageWaitTimeoutError as exc:
        raise HTTPException(status_code=504, detail=str(exc)) from exc

    return build_message_response(record)
