"""Internal route groups."""

from __future__ import annotations

from fastapi import APIRouter

from app.routes.internal.routing import router as model_router
from app.routes.internal.routing_billing_tasks import router as billing_tasks_router

router = APIRouter()
router.include_router(model_router)
router.include_router(billing_tasks_router)
