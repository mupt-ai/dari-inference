"""Versioned route groups for the routing API surface."""

from __future__ import annotations

from fastapi import APIRouter

from app.routes.v1.api_keys import router as api_keys_router
from app.routes.v1.auth_config import router as auth_config_router
from app.routes.v1.chat_completions import router as chat_completions_router
from app.routes.v1.generations import router as generations_router
from app.routes.v1.models import router as models_router

router = APIRouter()
router.include_router(auth_config_router)
router.include_router(models_router)
router.include_router(api_keys_router)
router.include_router(generations_router)
router.include_router(chat_completions_router)
