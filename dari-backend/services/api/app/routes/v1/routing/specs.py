"""Routers as specs: read one as a document, or apply a document to one."""

from __future__ import annotations

import re
from typing import Literal

import yaml
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.application import (
    OrganizationAccessError,
    OrganizationCredentialNotFoundError,
    OrganizationNotFoundError,
    OrganizationPermissionError,
    RouterPaymentRequiredError,
    RouterSpecService,
)
from agent_host.contracts import (
    ApplyRouterSpecPayload,
    RouterResponseBody,
    RouterSpecBody,
)
from app.dependencies import (
    OrganizationRouteAuthContext,
    get_db_session,
    get_organization_route_auth_context,
    get_router_spec_service,
)
from app.routes.v1.routing.views import _router_response_body

router = APIRouter(prefix="/organizations/{organization_id}/routers", tags=["routing"])


class _SpecDumper(yaml.SafeDumper):
    """Indents list items under their key, and writes a list of plain values,
    such as thinking levels, on one line."""

    def increase_indent(self, flow: bool = False, indentless: bool = False) -> None:
        super().increase_indent(flow, False)


def _represent_list(dumper: yaml.SafeDumper, items: list[object]) -> yaml.Node:
    flow = all(not isinstance(item, (dict, list)) for item in items)
    return dumper.represent_sequence("tag:yaml.org,2002:seq", items, flow_style=flow)


_SpecDumper.add_representer(list, _represent_list)


class _SpecLoader(yaml.SafeLoader):
    """YAML 1.2 booleans: only true and false, so a thinking level written
    `off` stays the word off."""


_SpecLoader.yaml_implicit_resolvers = {
    first: [
        (tag, regexp) for tag, regexp in resolvers if tag != "tag:yaml.org,2002:bool"
    ]
    for first, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
}
for _first in "tTfF":
    _SpecLoader.add_implicit_resolver(
        "tag:yaml.org,2002:bool",
        re.compile(r"^(?:true|True|TRUE|false|False|FALSE)$"),
        [_first],
    )
_SpecLoader.add_constructor(
    "tag:yaml.org,2002:bool",
    lambda loader, node: loader.construct_scalar(node).lower() == "true",
)


@router.get(
    "/{router_id}/spec",
    response_model=RouterSpecBody,
    response_model_exclude_defaults=True,
    responses={200: {"content": {"application/yaml": {}}}},
)
async def get_router_spec(
    router_id: str,
    format: Literal["json", "yaml"] = Query(default="json"),
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    service: RouterSpecService = Depends(get_router_spec_service),
) -> RouterSpecBody | Response:
    """The router as a spec, leaving out defaults and credentials; `yaml`
    gives the file `dari router apply` takes."""
    try:
        spec = await service.spec(
            session, org.organization_id, router_id, user_id=org.user_id
        )
    except OrganizationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OrganizationAccessError, OrganizationPermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return spec if format == "json" else spec_yaml_response(spec)


def spec_yaml_response(spec: RouterSpecBody) -> Response:
    """The spec as the YAML file `dari router apply` takes."""
    document = yaml.dump(
        spec.model_dump(mode="json", exclude_defaults=True),
        Dumper=_SpecDumper,
        sort_keys=False,
        allow_unicode=True,
        default_flow_style=False,
    )
    return Response(content=document, media_type="application/yaml")


@router.post("/apply", response_model=RouterResponseBody)
async def apply_router_spec(
    payload: ApplyRouterSpecPayload,
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    service: RouterSpecService = Depends(get_router_spec_service),
) -> RouterResponseBody:
    """Update a router to match the spec, or create it."""
    spec = payload.spec or _parse_spec_yaml(payload.spec_yaml or "")
    try:
        applied = await service.apply(
            session,
            org.organization_id,
            spec,
            user_id=org.user_id,
            router_id=payload.router_id,
        )
    except OrganizationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OrganizationAccessError, OrganizationPermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except RouterPaymentRequiredError as exc:
        # Not a bad spec: connect a subscription or key, then apply again.
        raise HTTPException(status_code=424, detail=str(exc)) from exc
    except (OrganizationCredentialNotFoundError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _router_response_body(applied)


def _parse_spec_yaml(text: str) -> RouterSpecBody:
    """A spec file's text as a spec, or a 400 naming what is wrong."""
    try:
        document = yaml.load(text, Loader=_SpecLoader)  # noqa: S506
    except yaml.YAMLError as exc:
        raise HTTPException(
            status_code=400, detail=f"Router spec is not YAML: {exc}"
        ) from exc
    if isinstance(document, dict) and "enabled_models" in document:
        raise HTTPException(
            status_code=400,
            detail="This is an older router manifest (enabled_models); create it with "
            "`dari router create -f <file>`, or list its models under models:.",
        )
    try:
        return RouterSpecBody.model_validate(document)
    except ValidationError as exc:
        problems = "; ".join(
            f"{'.'.join(str(part) for part in error['loc']) or 'spec'}: {error['msg']}"
            for error in exc.errors()
        )
        raise HTTPException(status_code=400, detail=f"Router spec: {problems}") from exc
