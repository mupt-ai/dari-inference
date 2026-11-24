"""Internal routes used by the routing runtime."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Header, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.application import RoutingRequestLogService
from agent_host.contracts import (
    RoutingRequestIngestPayload,
    RoutingRequestIngestResponseBody,
)
from app.dependencies import (
    require_internal_token,
    get_app_settings,
    get_db_session,
    get_routing_request_log_service,
)
from app.settings import Settings

router = APIRouter(prefix="/internal/routing", tags=["internal-routing"])

ROUTING_INGEST_MAX_BYTES = 64 * 1024 * 1024


@router.post(
    "/requests",
    response_model=RoutingRequestIngestResponseBody,
    status_code=status.HTTP_202_ACCEPTED,
)
async def ingest_routing_request(
    payload: RoutingRequestIngestPayload,
    internal_token: str | None = Header(default=None, alias="X-Dari-Internal-Token"),
    content_length: int | None = Header(default=None, alias="Content-Length"),
    settings: Settings = Depends(get_app_settings),
    session: AsyncSession = Depends(get_db_session),
    service: RoutingRequestLogService | None = Depends(get_routing_request_log_service),
) -> RoutingRequestIngestResponseBody:
    require_internal_token(settings, internal_token)
    if service is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Routing log storage is not configured.",
        )
    # The size cap relies on Content-Length, so chunked bodies that omit it
    # are rejected outright; the routing-service reporter always sends it.
    if content_length is None:
        raise HTTPException(
            status_code=status.HTTP_411_LENGTH_REQUIRED,
            detail="Content-Length is required.",
        )
    if content_length > ROUTING_INGEST_MAX_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="Routing ingest payload exceeds the size limit.",
        )
    try:
        result = await service.record_request(session, payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return RoutingRequestIngestResponseBody(id=result.id)
