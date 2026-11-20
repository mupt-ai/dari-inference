"""Experimental routers: publish one, list them, and set one up."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.application import (
    ExperimentalRouterService,
    ExperimentalRouterSummary,
    OrganizationAccessError,
    OrganizationPermissionError,
    RouterPaymentRequiredError,
)
from agent_host.contracts import (
    ExperimentalRouterResponseBody,
    ExperimentalRoutersResponseBody,
    PublishExperimentalRouterPayload,
    RouterResponseBody,
    RouterSpecBody,
)
from app.dependencies import (
    OrganizationRouteAuthContext,
    get_db_session,
    get_experimental_router_service,
    get_organization_route_auth_context,
)
from app.routes.v1.routing.specs import spec_yaml_response
from app.routes.v1.routing.views import _router_response_body

router = APIRouter(
    prefix="/organizations/{organization_id}/experimental-routers", tags=["routing"]
)


@router.get("", response_model=ExperimentalRoutersResponseBody)
async def list_experimental_routers(
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    session: AsyncSession = Depends(get_db_session),
    service: ExperimentalRouterService = Depends(get_experimental_router_service),
) -> ExperimentalRoutersResponseBody:
    experiments = await service.list_experimental_routers(session)
    return ExperimentalRoutersResponseBody(
        experimental_routers=[
            experimental_router_body(item, org.organization_id) for item in experiments
        ]
    )


@router.post("", response_model=ExperimentalRouterResponseBody)
async def publish_experimental_router(
    payload: PublishExperimentalRouterPayload,
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    session: AsyncSession = Depends(get_db_session),
    service: ExperimentalRouterService = Depends(get_experimental_router_service),
) -> ExperimentalRouterResponseBody:
    """Publish one of this organization's routers as `dari <agent> --router <name>`
    for everyone, or replace what this organization's flag publishes."""
    try:
        published = await service.publish(
            session,
            org.organization_id,
            source_router_id=payload.source_router_id,
            flag=payload.flag,
            name=payload.name,
            description=payload.description,
            allow_byok=payload.allow_byok,
            allow_managed=payload.allow_managed,
            user_id=org.user_id,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OrganizationAccessError, OrganizationPermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return experimental_router_body(published, org.organization_id)


@router.delete("/{flag}", status_code=204)
async def unpublish_experimental_router(
    flag: str,
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    session: AsyncSession = Depends(get_db_session),
    service: ExperimentalRouterService = Depends(get_experimental_router_service),
) -> None:
    """Stop publishing one of this organization's flags. Routers set up from
    it keep working."""
    try:
        await service.unpublish(
            session, flag=flag, organization_id=org.organization_id, user_id=org.user_id
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OrganizationAccessError, OrganizationPermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


# Templates are public to launch, so their specs are public to read: a
# self-hosted gateway pulls one with no hosted account. A spec names no
# credentials.
public_router = APIRouter(prefix="/router-templates", tags=["routing"])


@public_router.get(
    "/{flag}/spec",
    response_model=RouterSpecBody,
    response_model_exclude_defaults=True,
    responses={200: {"content": {"application/yaml": {}}}},
)
async def get_router_template_spec(
    flag: str,
    format: Literal["json", "yaml"] = Query(default="json"),
    session: AsyncSession = Depends(get_db_session),
    service: ExperimentalRouterService = Depends(get_experimental_router_service),
) -> RouterSpecBody | Response:
    """The template as a router spec, which a self-hosted gateway runs."""
    try:
        spec = await service.spec(session, flag)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return spec if format == "json" else spec_yaml_response(spec)


@router.post("/{flag}/apply", response_model=RouterResponseBody)
async def apply_experimental_router(
    flag: str,
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    session: AsyncSession = Depends(get_db_session),
    service: ExperimentalRouterService = Depends(get_experimental_router_service),
) -> RouterResponseBody:
    """Set up the experiment's router in this organization, or update the one
    set up earlier to what the experiment publishes now."""
    try:
        applied = await service.apply(
            session,
            org.organization_id,
            flag,
            user_id=org.user_id,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OrganizationAccessError, OrganizationPermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except RouterPaymentRequiredError as exc:
        # Connect a subscription or key, then apply again.
        raise HTTPException(status_code=424, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _router_response_body(applied)


def experimental_router_body(
    item: ExperimentalRouterSummary, organization_id: str
) -> ExperimentalRouterResponseBody:
    return ExperimentalRouterResponseBody(
        flag=item.flag,
        name=item.name,
        description=item.description,
        allow_byok=item.allow_byok,
        allow_managed=item.allow_managed,
        source_router_id=item.source_router_id,
        yours=item.organization_id == organization_id,
        updated_at=item.updated_at,
    )
