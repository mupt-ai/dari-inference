"""Internal routes for the routing service's Activity.

Activity lives in the routing service. The control plane only stores the
requests ``dari traces import`` uploads.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.application import RoutingRequestLogService
from app.dependencies import (
    get_app_settings,
    get_db_session,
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
