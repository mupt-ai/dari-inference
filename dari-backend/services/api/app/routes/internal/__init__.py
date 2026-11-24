"""Internal route groups."""

from __future__ import annotations

from fastapi import APIRouter

from app.routes.internal.activity import router as activity_router
from app.routes.internal.routing import router as model_router

router = APIRouter()
router.include_router(model_router)
router.include_router(activity_router)
