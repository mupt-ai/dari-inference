"""Internal routes used by the routing runtime."""

from __future__ import annotations

import secrets

from fastapi import APIRouter, Depends, Header, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.application import ModelRouterService
from agent_host.contracts import (
    ResolveRouterPayload,
    ResolveRouterResponseBody,
)
from app.dependencies import (
    get_app_settings,
    get_db_session,
    get_model_router_service,
)
from app.settings import Settings

router = APIRouter(prefix="/internal/routing", tags=["internal-routing"])


@router.post("/routers/{router_id}/resolve", response_model=ResolveRouterResponseBody)
async def resolve_model_router(
    router_id: str,
    payload: ResolveRouterPayload,
    internal_token: str | None = Header(default=None, alias="X-Dari-Internal-Token"),
    settings: Settings = Depends(get_app_settings),
    session: AsyncSession = Depends(get_db_session),
    service: ModelRouterService = Depends(get_model_router_service),
) -> ResolveRouterResponseBody:
    if not settings.routing_internal_token:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Routing internal auth is not configured.",
        )
    if internal_token is None or not secrets.compare_digest(
        internal_token, settings.routing_internal_token
    ):
        raise HTTPException(
            status_code=401, detail="Missing or invalid internal token."
        )

    try:
        if payload.api_key is not None:
            resolved = await service.resolve_router(
                session,
                router_id=router_id,
                plaintext_api_key=payload.api_key,
            )
        elif payload.organization_id is not None:
            resolved = await service.resolve_router_for_organization(
                session,
                router_id=router_id,
                organization_id=payload.organization_id,
            )
        else:
            raise HTTPException(
                status_code=400,
                detail="Either api_key or organization_id is required.",
            )
    except ValueError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    if resolved is None:
        raise HTTPException(
            status_code=401, detail="Missing or invalid router/API key."
        )
    return ResolveRouterResponseBody(
        organization_id=resolved.organization_id,
        enabled_models=list(resolved.enabled_models),
        provider_keys=resolved.provider_keys,
        provider_key_sources=resolved.provider_key_sources,
        routing_strategy=resolved.routing_strategy,
        heuristic_config=resolved.heuristic_config,
        model_prices={
            model: {"input": cost.input, "output": cost.output}
            for model, cost in resolved.model_prices.items()
        },
        evals=[
            {
                "id": eval_record.id,
                "name": eval_record.name,
                "description": eval_record.description,
                "min_score": eval_record.min_score,
                "max_score": eval_record.max_score,
                "source_kind": eval_record.source_kind,
                "scores": [
                    {
                        "model_id": score.model_id,
                        "score": score.score,
                        "notes": score.notes,
                    }
                    for score in eval_record.scores
                ],
            }
            for eval_record in resolved.evals
        ],
    )
