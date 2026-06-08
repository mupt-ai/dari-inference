"""Organization eval scorecard routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.application import (
    EvalNotFoundError,
    EvalService,
    OrganizationAccessError,
    OrganizationNotFoundError,
    OrganizationPermissionError,
)
from agent_host.contracts import (
    CreateEvalPayload,
    EvalResponseBody,
    EvalsResponseBody,
    EvalSummaryResponseBody,
    SetEvalScoresPayload,
    UpdateEvalPayload,
)
from app.dependencies import get_current_user_id, get_db_session, get_eval_service

router = APIRouter(prefix="/organizations/{organization_id}/evals", tags=["evals"])


@router.get("", response_model=EvalsResponseBody)
async def list_evals(
    organization_id: str,
    session: AsyncSession = Depends(get_db_session),
    user_id: str = Depends(get_current_user_id),
    service: EvalService = Depends(get_eval_service),
) -> EvalsResponseBody:
    try:
        evals = await service.list_evals(session, organization_id, user_id=user_id)
    except OrganizationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OrganizationAccessError, OrganizationPermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return EvalsResponseBody(
        evals=[
            EvalSummaryResponseBody.model_validate(item, from_attributes=True)
            for item in evals
        ]
    )


@router.post("", response_model=EvalResponseBody)
async def create_eval(
    organization_id: str,
    payload: CreateEvalPayload,
    response: Response,
    session: AsyncSession = Depends(get_db_session),
    user_id: str = Depends(get_current_user_id),
    service: EvalService = Depends(get_eval_service),
) -> EvalResponseBody:
    try:
        created = await service.create_eval(
            session,
            organization_id,
            user_id=user_id,
            name=payload.name,
            description=payload.description,
            metric_name=payload.metric_name,
            metric_unit=payload.metric_unit,
            higher_is_better=payload.higher_is_better,
            scores=payload.scores,
        )
    except OrganizationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OrganizationAccessError, OrganizationPermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    response.status_code = status.HTTP_201_CREATED
    return EvalResponseBody.model_validate(created, from_attributes=True)


@router.get("/{eval_id}", response_model=EvalResponseBody)
async def get_eval(
    organization_id: str,
    eval_id: str,
    session: AsyncSession = Depends(get_db_session),
    user_id: str = Depends(get_current_user_id),
    service: EvalService = Depends(get_eval_service),
) -> EvalResponseBody:
    try:
        found = await service.get_eval(
            session, organization_id, eval_id, user_id=user_id
        )
    except (OrganizationNotFoundError, EvalNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OrganizationAccessError, OrganizationPermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return EvalResponseBody.model_validate(found, from_attributes=True)


@router.put("/{eval_id}", response_model=EvalResponseBody)
async def update_eval(
    organization_id: str,
    eval_id: str,
    payload: UpdateEvalPayload,
    session: AsyncSession = Depends(get_db_session),
    user_id: str = Depends(get_current_user_id),
    service: EvalService = Depends(get_eval_service),
) -> EvalResponseBody:
    try:
        updated = await service.update_eval(
            session,
            organization_id,
            eval_id,
            user_id=user_id,
            name=payload.name,
            description=payload.description,
            metric_name=payload.metric_name,
            metric_unit=payload.metric_unit,
            higher_is_better=payload.higher_is_better,
        )
    except (OrganizationNotFoundError, EvalNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OrganizationAccessError, OrganizationPermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return EvalResponseBody.model_validate(updated, from_attributes=True)


@router.delete("/{eval_id}", response_model=EvalResponseBody)
async def delete_eval(
    organization_id: str,
    eval_id: str,
    session: AsyncSession = Depends(get_db_session),
    user_id: str = Depends(get_current_user_id),
    service: EvalService = Depends(get_eval_service),
) -> EvalResponseBody:
    try:
        deleted = await service.delete_eval(
            session, organization_id, eval_id, user_id=user_id
        )
    except (OrganizationNotFoundError, EvalNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OrganizationAccessError, OrganizationPermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return EvalResponseBody.model_validate(deleted, from_attributes=True)


@router.put("/{eval_id}/scores", response_model=EvalResponseBody)
async def replace_eval_scores(
    organization_id: str,
    eval_id: str,
    payload: SetEvalScoresPayload,
    session: AsyncSession = Depends(get_db_session),
    user_id: str = Depends(get_current_user_id),
    service: EvalService = Depends(get_eval_service),
) -> EvalResponseBody:
    try:
        updated = await service.replace_scores(
            session,
            organization_id,
            eval_id,
            user_id=user_id,
            scores=payload.scores,
        )
    except (OrganizationNotFoundError, EvalNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OrganizationAccessError, OrganizationPermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return EvalResponseBody.model_validate(updated, from_attributes=True)


@router.post("/{eval_id}/scores", response_model=EvalResponseBody)
async def append_eval_scores(
    organization_id: str,
    eval_id: str,
    payload: SetEvalScoresPayload,
    session: AsyncSession = Depends(get_db_session),
    user_id: str = Depends(get_current_user_id),
    service: EvalService = Depends(get_eval_service),
) -> EvalResponseBody:
    try:
        updated = await service.append_scores(
            session,
            organization_id,
            eval_id,
            user_id=user_id,
            scores=payload.scores,
        )
    except (OrganizationNotFoundError, EvalNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OrganizationAccessError, OrganizationPermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return EvalResponseBody.model_validate(updated, from_attributes=True)
