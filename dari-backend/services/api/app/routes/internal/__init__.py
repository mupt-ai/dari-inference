"""Internal route groups."""

from __future__ import annotations

from fastapi import APIRouter

from app.routes.internal.routing import router as model_router

router = APIRouter()
router.include_router(model_router)
