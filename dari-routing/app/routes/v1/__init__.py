"""Versioned route groups for the routing API surface."""

from __future__ import annotations

from fastapi import APIRouter

from app.routes.v1.chat_completions import router as chat_completions_router
from app.routes.v1.models import router as models_router

router = APIRouter(prefix="/v1")
router.include_router(models_router)
router.include_router(chat_completions_router)
