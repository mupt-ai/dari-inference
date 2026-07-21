"""Organization-wide routing activity endpoints."""

from fastapi import APIRouter

from app.routes.v1.routing.activity_conversations import (
    router as conversations_router,
)
from app.routes.v1.routing.activity_core import router as core_router
from app.routes.v1.routing.activity_tools import router as tools_router

router = APIRouter(
    prefix="/organizations/{organization_id}/routing/activity",
    tags=["routing"],
)
router.include_router(core_router)
router.include_router(conversations_router)
router.include_router(tools_router)
