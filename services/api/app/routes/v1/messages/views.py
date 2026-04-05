"""Public message routes, including async, sync, and SSE surfaces."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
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
    "/sessions/{session_id}/messages",
    response_model=MessageResponseBody,
    status_code=status.HTTP_202_ACCEPTED,
)
async def send_message_async(
    session_id: str,
    message: SendMessagePayload,
    response: Response,
    request: Request,
    principal_id: str = Depends(get_principal_id),
    session: AsyncSession = Depends(get_db_session),
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_db_session_factory),
    message_service: MessageService = Depends(get_message_service),
) -> MessageResponseBody:
    """Queue a message and return its durable queued record immediately."""
    try:
        record = await message_service.enqueue_message(
            session,
            session_id=session_id,
            principal_id=principal_id,
            parts=[part.model_dump() for part in message.parts],
            metadata=message.metadata or None,
        )
    except SessionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except SessionAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc

    background_tasks = getattr(request.app.state, "message_background_tasks", None)
    if not isinstance(background_tasks, set):
        raise RuntimeError("Message background task set is not configured.")

    task = asyncio.create_task(
        message_service.process_session_queue(
            session_factory,
            session_id=session_id,
            processor=OpenAIAgentsAdapter(session_factory),
        )
    )
    background_tasks.add(task)
    task.add_done_callback(background_tasks.discard)

    response.headers["Location"] = (
        f"{str(request.base_url).rstrip('/')}/v1/sessions/"
        f"{session_id}/messages/{record.id}"
    )
    response.headers["Retry-After"] = "1"
    return build_message_response(record)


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
