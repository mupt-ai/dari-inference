"""Health check routes."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Request
from pydantic import BaseModel

from app.constants import PUBLIC_API_PREFIX
from app.dependencies import get_app_settings

router = APIRouter(tags=["health"])


class HealthResponse(BaseModel):
    """Minimal health response for Cloud Run and local smoke tests."""

    status: str
    app_env: str
    api_prefix: str
    request_id: Optional[str] = None


@router.get("/healthz", response_model=HealthResponse)
async def get_health(request: Request) -> HealthResponse:
    """Return a cheap liveness response for readiness/liveness checks."""
    settings = get_app_settings(request)
    return HealthResponse(
        status="ok",
        app_env=settings.app_env,
        api_prefix=PUBLIC_API_PREFIX,
        request_id=getattr(request.state, "request_id", None),
    )
