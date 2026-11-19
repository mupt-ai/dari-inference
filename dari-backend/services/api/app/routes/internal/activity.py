"""Internal routes for the routing service's Activity reads.

Activity's queries live in the gateway (``dari/packages/gateway/src/
activity/``) and run on the routing service over a read-only database
connection. The control plane only says who a caller is and serves the
retained payloads it stored.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.application.errors import (
    OrganizationAccessError,
    OrganizationNotFoundError,
    OrganizationPermissionError,
)
from agent_host.application.organizations import (
    OrganizationService,
    _require_admin_membership,
)
from app.dependencies import (
    get_app_settings,
    get_db_session,
    get_organization_route_auth_context,
    get_organization_service,
    require_internal_token,
)
from app.settings import Settings


def _internal(
    internal_token: str | None = Header(default=None, alias="X-Dari-Internal-Token"),
    settings: Settings = Depends(get_app_settings),
) -> None:
    require_internal_token(settings, internal_token)


router = APIRouter(
    prefix="/internal/routing/activity",
    tags=["internal-routing"],
    dependencies=[Depends(_internal)],
)


class ActivityCallerPayload(BaseModel):
    # The path's organization: an ID, or "current" for an org API key's own.
    organization_ref: str
    # The caller's bearer token: a user session JWT, or an org API key.
    token: str


class ActivityCallerResponseBody(BaseModel):
    organization_id: str


class ActivityBlobPayload(BaseModel):
    bucket: str
    object_key: str


@router.post("/caller", response_model=ActivityCallerResponseBody)
async def activity_caller(
    payload: ActivityCallerPayload,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
    organizations: OrganizationService = Depends(get_organization_service),
) -> ActivityCallerResponseBody:
    """The organization an admin caller may read Activity for.

    Answers 401 for a caller it cannot authenticate and 403 or 404 for one
    that is not an admin of the organization, with the API's own detail.
    """
    context = await get_organization_route_auth_context(
        organization_id=payload.organization_ref,
        request=request,
        session=session,
        token=payload.token or None,
        organization_service=organizations,
    )
    try:
        await _require_admin_membership(
            session,
            organization_id=context.organization_id,
            user_id=context.user_id,
        )
    except OrganizationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OrganizationAccessError, OrganizationPermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return ActivityCallerResponseBody(organization_id=context.organization_id)


@router.post("/blobs/read")
async def read_activity_blob(
    payload: ActivityBlobPayload, request: Request
) -> StreamingResponse:
    """A retained routing payload's bytes; 404 when none is stored there."""
    chunks = request.app.state.object_store.read_object_chunks(
        bucket=payload.bucket,
        object_key=payload.object_key,
    )
    try:
        first: bytes | None = await anext(chunks)
    except StopAsyncIteration:
        first = None
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="No payload is stored.") from exc

    async def body():  # noqa: ANN202
        if first is not None:
            yield first
        async for chunk in chunks:
            yield chunk

    return StreamingResponse(body(), media_type="application/octet-stream")
