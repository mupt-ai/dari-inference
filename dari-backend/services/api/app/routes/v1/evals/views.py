"""Organization eval scorecard routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.application import (
    EvalModelFilter,
    EvalNotFoundError,
    EvalService,
    OrganizationAccessError,
    OrganizationNotFoundError,
    OrganizationPermissionError,
)
from agent_host.contracts import (
    REASONING_EFFORT_VALUES,
    CreateEvalPayload,
    EvalImputationCardResponseBody,
    EvalResponseBody,
    EvalScorePreviewInputsPayload,
    EvalScorePreviewInputsResponseBody,
    EvalsResponseBody,
    EvalSummaryResponseBody,
    SetEvalScoresPayload,
    UpdateEvalPayload,
)
from agent_host.application.routing_model_catalog import (
    router_model_execution_configs,
)
from app.dependencies import (
    OrganizationRouteAuthContext,
    get_db_session,
    get_eval_service,
    get_organization_route_auth_context,
)

router = APIRouter(prefix="/organizations/{organization_id}/evals", tags=["evals"])


def _parse_model_filter(value: str) -> EvalModelFilter:
    """Parse `<model_id>` or `<model_id>:<level>,<level>`.

    Eval model ids are free-form, so a suffix only counts as thinking levels
    when every entry is a known level.
    """
    model_id, separator, suffix = value.rpartition(":")
    levels = tuple(level.strip().lower() for level in suffix.split(","))
    if (
        separator
        and model_id
        and all(level in REASONING_EFFORT_VALUES for level in levels)
    ):
        return EvalModelFilter(model_id=model_id.strip(), thinking_levels=levels)
    return EvalModelFilter(model_id=value.strip())


@router.get("", response_model=EvalsResponseBody)
async def list_evals(
    model: list[str] = Query(
        default_factory=list,
        description=(
            "Keep evals that score every given model. Append `:<level>,<level>` "
            "to require any of those thinking levels for that model."
        ),
    ),
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    service: EvalService = Depends(get_eval_service),
) -> EvalsResponseBody:
    try:
        evals = await service.list_evals(
            session,
            org.organization_id,
            user_id=org.user_id,
            model_filters=[_parse_model_filter(value) for value in model],
        )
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
    payload: CreateEvalPayload,
    response: Response,
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    service: EvalService = Depends(get_eval_service),
) -> EvalResponseBody:
    try:
        created = await service.create_eval(
            session,
            org.organization_id,
            user_id=org.user_id,
            name=payload.name,
            description=payload.description,
            min_score=payload.min_score,
            max_score=payload.max_score,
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


@router.post(
    "/score-preview-inputs",
    response_model=EvalScorePreviewInputsResponseBody,
)
async def get_eval_score_preview_inputs(
    payload: EvalScorePreviewInputsPayload,
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    service: EvalService = Depends(get_eval_service),
) -> EvalScorePreviewInputsResponseBody:
    try:
        model_configs = await router_model_execution_configs(
            session,
            payload.model_ids,
            organization_id=org.organization_id,
        )
        evals = await service.list_eval_details(
            session,
            org.organization_id,
            user_id=org.user_id,
            model_configs=model_configs,
        )
        references = await service.resolve_public_catalog(
            session,
            model_configs=model_configs,
        )
    except OrganizationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OrganizationAccessError, OrganizationPermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return EvalScorePreviewInputsResponseBody(
        evals=[
            EvalResponseBody.model_validate(item, from_attributes=True)
            for item in evals
        ],
        imputation_reference_evals=[
            EvalImputationCardResponseBody.model_validate(card, from_attributes=True)
            for card in references
            if card.updated_at is not None and card.scores
        ],
    )


@router.get("/{eval_id}", response_model=EvalResponseBody)
async def get_eval(
    eval_id: str,
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    service: EvalService = Depends(get_eval_service),
) -> EvalResponseBody:
    try:
        found = await service.get_eval(
            session,
            org.organization_id,
            eval_id,
            user_id=org.user_id,
        )
    except (OrganizationNotFoundError, EvalNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OrganizationAccessError, OrganizationPermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return EvalResponseBody.model_validate(found, from_attributes=True)


@router.put("/{eval_id}", response_model=EvalResponseBody)
async def update_eval(
    eval_id: str,
    payload: UpdateEvalPayload,
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    service: EvalService = Depends(get_eval_service),
) -> EvalResponseBody:
    try:
        updated = await service.update_eval(
            session,
            org.organization_id,
            eval_id,
            user_id=org.user_id,
            name=payload.name,
            description=payload.description,
            min_score=payload.min_score,
            max_score=payload.max_score,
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
    eval_id: str,
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    service: EvalService = Depends(get_eval_service),
) -> EvalResponseBody:
    try:
        deleted = await service.delete_eval(
            session,
            org.organization_id,
            eval_id,
            user_id=org.user_id,
        )
    except (OrganizationNotFoundError, EvalNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OrganizationAccessError, OrganizationPermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return EvalResponseBody.model_validate(deleted, from_attributes=True)


@router.put("/{eval_id}/scores", response_model=EvalResponseBody)
async def replace_eval_scores(
    eval_id: str,
    payload: SetEvalScoresPayload,
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    service: EvalService = Depends(get_eval_service),
) -> EvalResponseBody:
    try:
        updated = await service.replace_scores(
            session,
            org.organization_id,
            eval_id,
            user_id=org.user_id,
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
    eval_id: str,
    payload: SetEvalScoresPayload,
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    service: EvalService = Depends(get_eval_service),
) -> EvalResponseBody:
    try:
        updated = await service.append_scores(
            session,
            org.organization_id,
            eval_id,
            user_id=org.user_id,
            scores=payload.scores,
        )
    except (OrganizationNotFoundError, EvalNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OrganizationAccessError, OrganizationPermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return EvalResponseBody.model_validate(updated, from_attributes=True)
