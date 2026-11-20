"""Internal routes for the routing service's Activity.

Activity's queries live in the gateway (``dari/packages/gateway/src/
activity/``) and run on the routing service over a read-only database
connection. The control plane says who a caller is, serves the retained
payloads it stored, stores the git events the gateway reads from retained
requests and the commits the Dari CLI's git hook reports through it, and
stores the requests ``dari traces import`` uploads.
"""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.application import RoutingRequestLogService
from agent_host.application.errors import (
    OrganizationAccessError,
    OrganizationNotFoundError,
    OrganizationPermissionError,
)
from agent_host.application.organizations import (
    OrganizationService,
    _require_admin_membership,
)
from agent_host.application.routing_git_events import git_event_rows
from agent_host.contracts.routing_api import (
    RoutingGitEventIngest,
    RoutingSourceProtocol,
)
from agent_host.db.models import RoutingGitEvent, RoutingRequest
from app.dependencies import (
    get_app_settings,
    get_db_session,
    get_organization_route_auth_context,
    get_organization_service,
    get_routing_request_log_service,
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
    user_id: str


class ActivityBlobPayload(BaseModel):
    bucket: str
    object_key: str


class ActivityImportPayload(BaseModel):
    organization_id: str
    # The admin importing, who creates the Imported router when there is none.
    user_id: str
    # One request's report as the routing ingest takes it, without a router.
    request: dict[str, object]


class ActivityImportResponseBody(BaseModel):
    id: str
    # False when a request with the report's ID was already stored.
    created: bool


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
    return ActivityCallerResponseBody(
        organization_id=context.organization_id, user_id=context.user_id
    )


@router.post("/imports", response_model=ActivityImportResponseBody)
async def import_activity_request(
    payload: ActivityImportPayload,
    session: AsyncSession = Depends(get_db_session),
    service: RoutingRequestLogService | None = Depends(get_routing_request_log_service),
) -> ActivityImportResponseBody:
    """Store one request an agent made outside Dari, for an admitted caller.

    It lands under the organization's Imported router with token counts only;
    nothing is billed for it.
    """
    if service is None:
        raise HTTPException(
            status_code=503, detail="Routing log storage is not configured."
        )
    try:
        result = await service.record_imported_request(
            session,
            organization_id=payload.organization_id,
            user_id=payload.user_id,
            report=payload.request,
        )
    except ValidationError as exc:
        detail = "; ".join(
            f"{'.'.join(str(part) for part in error['loc'])}: {error['msg']}"
            for error in exc.errors()
        )
        raise HTTPException(status_code=422, detail=detail) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return ActivityImportResponseBody(id=result.id, created=result.created)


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


class ActivityGitEventsPayload(BaseModel):
    organization_id: str
    routing_request_id: str
    events: list[RoutingGitEventIngest] = Field(max_length=500)


@router.post("/git-events", status_code=204)
async def save_activity_git_events(
    payload: ActivityGitEventsPayload,
    session: AsyncSession = Depends(get_db_session),
) -> None:
    """Store a step's git events, read from its retained request after the fact.

    A step that already has events keeps them, so a backfill can run again;
    a step with no agent session has none to keep.
    """
    step = (
        await session.execute(
            select(
                RoutingRequest.source_protocol,
                RoutingRequest.agent_session_id,
                RoutingRequest.received_at,
            ).where(
                RoutingRequest.id == payload.routing_request_id,
                RoutingRequest.organization_id == payload.organization_id,
            )
        )
    ).one_or_none()
    if step is None or not step.agent_session_id or not step.source_protocol:
        return
    existing = await session.scalar(
        select(RoutingGitEvent.id)
        .where(RoutingGitEvent.routing_request_id == payload.routing_request_id)
        .limit(1)
    )
    if existing is not None:
        return
    session.add_all(
        git_event_rows(
            payload.events,
            organization_id=payload.organization_id,
            routing_request_id=payload.routing_request_id,
            source_protocol=step.source_protocol,
            agent_session_id=step.agent_session_id,
            occurred_at=step.received_at,
        )
    )
    await session.commit()


class ActivitySessionGitEventsPayload(BaseModel):
    organization_id: str
    source_protocol: RoutingSourceProtocol
    agent_session_id: str = Field(min_length=1, max_length=64)
    events: list[RoutingGitEventIngest] = Field(min_length=1, max_length=50)


@router.post("/git-events/session", status_code=204)
async def save_activity_session_git_events(
    payload: ActivitySessionGitEventsPayload,
    session: AsyncSession = Depends(get_db_session),
) -> None:
    """Store the commits a session's git hook reported, now.

    A commit the session already has is kept once, so a hook can run again.
    """
    known = set(
        await session.scalars(
            select(RoutingGitEvent.commit_sha).where(
                RoutingGitEvent.organization_id == payload.organization_id,
                RoutingGitEvent.agent_session_id == payload.agent_session_id,
                RoutingGitEvent.kind == "commit",
            )
        )
    )
    session.add_all(
        git_event_rows(
            (event for event in payload.events if event.commit_sha not in known),
            organization_id=payload.organization_id,
            routing_request_id=None,
            source_protocol=payload.source_protocol,
            agent_session_id=payload.agent_session_id,
            occurred_at=datetime.now(UTC),
        )
    )
    await session.commit()
