"""Read-only Dari eval catalog sourced from official company reports."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from agent_host.application.official_evals import (
    OfficialEvalCatalog,
    load_official_eval_catalog,
)
from app.dependencies import OrganizationRouteAuthContext, get_organization_route_auth_context

router = APIRouter(
    prefix="/organizations/{organization_id}/dari-evals",
    tags=["dari-evals"],
)


@router.get("", response_model=OfficialEvalCatalog)
async def list_official_evals(
    model_id: list[str] | None = Query(default=None),
    benchmark: list[str] | None = Query(default=None),
    publisher: list[str] | None = Query(default=None),
    _: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
) -> OfficialEvalCatalog:
    """Return first-party reported results, optionally filtered by exact values."""
    catalog = load_official_eval_catalog()
    model_ids = set(model_id or ())
    benchmarks = set(benchmark or ())
    publishers = set(publisher or ())
    if not (model_ids or benchmarks or publishers):
        return catalog

    observations = tuple(
        item
        for item in catalog.observations
        if (not model_ids or item.model_id in model_ids)
        and (not benchmarks or item.benchmark in benchmarks)
        and (not publishers or item.source.publisher in publishers)
    )
    visible_model_ids = model_ids or {item.model_id for item in observations}
    coverage = tuple(
        item for item in catalog.coverage if item.model_id in visible_model_ids
    )
    return catalog.model_copy(
        update={"coverage": coverage, "observations": observations}
    )
