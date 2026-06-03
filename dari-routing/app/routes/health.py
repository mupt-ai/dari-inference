"""Health check routes."""

from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel

router = APIRouter(tags=["health"])


class HealthResponse(BaseModel):
    """Minimal health response for Cloud Run and local smoke tests."""

    status: str


@router.get("/health", response_model=HealthResponse)
@router.get("/healthz", response_model=HealthResponse)
async def get_health() -> HealthResponse:
    """Return a cheap liveness response for readiness/liveness checks."""
    return HealthResponse(status="ok")
