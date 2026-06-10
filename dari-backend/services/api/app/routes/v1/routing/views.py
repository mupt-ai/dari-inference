"""Organization router routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.application import (
    EvalNotFoundError,
    OrganizationAccessError,
    OrganizationNotFoundError,
    OrganizationPermissionError,
    ModelRouterService,
)
from agent_host.contracts import (
    CreateRouterPayload,
    RouterModelCatalogResponseBody,
    RouterModelGroupResponseBody,
    RouterModelResponseBody,
    RouterResponseBody,
    RoutersResponseBody,
    UpdateRouterPayload,
)
from app.dependencies import (
    get_current_user_id,
    get_db_session,
    get_model_router_service,
)

router = APIRouter(prefix="/organizations/{organization_id}/routers", tags=["routing"])


@router.get("", response_model=RoutersResponseBody)
async def list_routers(
    organization_id: str,
    session: AsyncSession = Depends(get_db_session),
    user_id: str = Depends(get_current_user_id),
    service: ModelRouterService = Depends(get_model_router_service),
) -> RoutersResponseBody:
    try:
        routers = await service.list_routers(session, organization_id, user_id=user_id)
    except OrganizationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OrganizationAccessError, OrganizationPermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return RoutersResponseBody(
        routers=[
            RouterResponseBody.model_validate(item, from_attributes=True)
            for item in routers
        ]
    )


@router.post("", response_model=RouterResponseBody)
async def create_router(
    organization_id: str,
    payload: CreateRouterPayload,
    response: Response,
    session: AsyncSession = Depends(get_db_session),
    user_id: str = Depends(get_current_user_id),
    service: ModelRouterService = Depends(get_model_router_service),
) -> RouterResponseBody:
    try:
        created = await service.create_router(
            session,
            organization_id,
            user_id=user_id,
            name=payload.name,
            enabled_models=payload.enabled_models,
            provider_keys=payload.provider_keys,
            provider_key_sources=payload.provider_key_sources,
            zdr=payload.zdr,
            eval_ids=payload.eval_ids,
            routing_strategy=payload.routing_strategy,
            heuristic_config=(
                payload.heuristic_config.model_dump()
                if payload.heuristic_config is not None
                else None
            ),
        )
    except (OrganizationNotFoundError, EvalNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OrganizationAccessError, OrganizationPermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    response.status_code = status.HTTP_201_CREATED
    return RouterResponseBody.model_validate(created, from_attributes=True)


@router.get("/model-catalog", response_model=RouterModelCatalogResponseBody)
async def list_router_model_catalog(
    organization_id: str,
    session: AsyncSession = Depends(get_db_session),
    user_id: str = Depends(get_current_user_id),
    service: ModelRouterService = Depends(get_model_router_service),
) -> RouterModelCatalogResponseBody:
    try:
        groups = await service.list_model_catalog(
            session, organization_id, user_id=user_id
        )
    except OrganizationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OrganizationAccessError, OrganizationPermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return RouterModelCatalogResponseBody(
        groups=[
            RouterModelGroupResponseBody(
                provider=group.provider,
                provider_label=group.provider_label,
                models=[
                    RouterModelResponseBody.model_validate(model, from_attributes=True)
                    for model in group.models
                ],
            )
            for group in groups
        ]
    )


@router.get("/{router_id}", response_model=RouterResponseBody)
async def get_router(
    organization_id: str,
    router_id: str,
    session: AsyncSession = Depends(get_db_session),
    user_id: str = Depends(get_current_user_id),
    service: ModelRouterService = Depends(get_model_router_service),
) -> RouterResponseBody:
    try:
        found = await service.get_router(
            session, organization_id, router_id, user_id=user_id
        )
    except OrganizationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OrganizationAccessError, OrganizationPermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return RouterResponseBody.model_validate(found, from_attributes=True)


@router.put("/{router_id}", response_model=RouterResponseBody)
async def update_router(
    organization_id: str,
    router_id: str,
    payload: UpdateRouterPayload,
    session: AsyncSession = Depends(get_db_session),
    user_id: str = Depends(get_current_user_id),
    service: ModelRouterService = Depends(get_model_router_service),
) -> RouterResponseBody:
    try:
        updated = await service.update_router(
            session,
            organization_id,
            router_id,
            user_id=user_id,
            name=payload.name,
            enabled_models=payload.enabled_models,
            provider_keys=payload.provider_keys,
            provider_key_sources=payload.provider_key_sources,
            zdr=payload.zdr,
            eval_ids=payload.eval_ids,
            routing_strategy=payload.routing_strategy,
            heuristic_config=(
                payload.heuristic_config.model_dump()
                if payload.heuristic_config is not None
                else None
            ),
        )
    except (OrganizationNotFoundError, EvalNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OrganizationAccessError, OrganizationPermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return RouterResponseBody.model_validate(updated, from_attributes=True)


@router.delete("/{router_id}", response_model=RouterResponseBody)
async def delete_router(
    organization_id: str,
    router_id: str,
    session: AsyncSession = Depends(get_db_session),
    user_id: str = Depends(get_current_user_id),
    service: ModelRouterService = Depends(get_model_router_service),
) -> RouterResponseBody:
    try:
        deleted = await service.delete_router(
            session, organization_id, router_id, user_id=user_id
        )
    except OrganizationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OrganizationAccessError, OrganizationPermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return RouterResponseBody.model_validate(deleted, from_attributes=True)
