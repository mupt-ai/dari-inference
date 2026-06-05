"""Routing generation metadata routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from agent_host.db import RoutingGeneration, RoutingProviderCall
from app.dependencies import get_current_routing_user_id, get_db_session
from app.schemas.generations import (
    RoutingGenerationResponseBody,
    RoutingGenerationsResponseBody,
    RoutingProviderCallResponseBody,
)

router = APIRouter(tags=["generations"])


@router.get("/generations", response_model=RoutingGenerationsResponseBody)
async def list_generations(
    limit: int = Query(default=100, ge=1, le=200),
    user_id: str = Depends(get_current_routing_user_id),
    session: AsyncSession = Depends(get_db_session),
) -> RoutingGenerationsResponseBody:
    """List recent routing generations owned by the signed-in user."""
    result = await session.execute(
        select(RoutingGeneration)
        .options(selectinload(RoutingGeneration.provider_calls))
        .where(RoutingGeneration.user_id == user_id)
        .order_by(RoutingGeneration.created_at.desc(), RoutingGeneration.id.desc())
        .limit(limit)
    )
    return RoutingGenerationsResponseBody(
        generations=[_generation_response(item) for item in result.scalars()]
    )


@router.get("/generation", response_model=RoutingGenerationResponseBody)
async def get_generation(
    id: str = Query(min_length=1),
    user_id: str = Depends(get_current_routing_user_id),
    session: AsyncSession = Depends(get_db_session),
) -> RoutingGenerationResponseBody:
    """Return one OpenRouter-style generation metadata record by id."""
    result = await session.execute(
        select(RoutingGeneration)
        .options(selectinload(RoutingGeneration.provider_calls))
        .where(RoutingGeneration.id == id, RoutingGeneration.user_id == user_id)
    )
    generation = result.scalar_one_or_none()
    if generation is None:
        raise HTTPException(status_code=404, detail="Generation not found.")
    return _generation_response(generation)


def _generation_response(
    generation: RoutingGeneration,
) -> RoutingGenerationResponseBody:
    metadata = generation.metadata_json or {}
    return RoutingGenerationResponseBody(
        id=generation.id,
        request_id=generation.request_id,
        requested_model=generation.requested_model,
        selected_model=generation.selected_model,
        status=generation.status,
        stream=generation.stream,
        error_code=generation.error_code,
        error_message=generation.error_message,
        prompt_tokens=generation.prompt_tokens,
        completion_tokens=generation.completion_tokens,
        total_tokens=generation.total_tokens,
        created_at=generation.created_at,
        completed_at=generation.completed_at,
        request_metadata=_dict_or_none(metadata.get("request_metadata")),
        routing=_dict_or_none(metadata.get("routing")),
        routing_selection=_dict_or_none(metadata.get("routing_selection")),
        stream_options=_dict_or_none(metadata.get("stream_options")),
        user=metadata.get("user") if isinstance(metadata.get("user"), str) else None,
        provider_calls=[
            _provider_call_response(call)
            for call in sorted(
                generation.provider_calls,
                key=lambda item: (item.created_at, item.id),
            )
        ],
    )


def _provider_call_response(
    call: RoutingProviderCall,
) -> RoutingProviderCallResponseBody:
    metadata = call.metadata_json or {}
    public_model = metadata.get("public_model")
    return RoutingProviderCallResponseBody(
        id=call.id,
        purpose=call.purpose,
        provider=call.provider,
        api=call.api,
        model=call.model,
        status=call.status,
        upstream_generation_id=call.upstream_generation_id,
        upstream_request_id=call.upstream_request_id,
        upstream_response_id=call.upstream_response_id,
        error_code=call.error_code,
        error_message=call.error_message,
        prompt_tokens=call.prompt_tokens,
        completion_tokens=call.completion_tokens,
        total_tokens=call.total_tokens,
        latency_ms=call.latency_ms,
        created_at=call.created_at,
        completed_at=call.completed_at,
        public_model=public_model if isinstance(public_model, str) else None,
    )


def _dict_or_none(value: object) -> dict[str, object] | None:
    return value if isinstance(value, dict) else None
