"""Versioned route groups for the public API surface."""

from __future__ import annotations

from fastapi import APIRouter

from app.constants import PUBLIC_API_PREFIX
from app.routes.v1.admin import router as admin_router
from app.routes.v1.auth import router as auth_router
from app.routes.v1.agents import (
    router as agents_router,
    user_router as agents_user_router,
)
from app.routes.v1.billing import router as billing_router
from app.routes.v1.costs import router as costs_router
from app.routes.v1.credentials import router as credentials_router
from app.routes.v1.files import router as files_router
from app.routes.v1.messages import router as messages_router
from app.routes.v1.organizations import router as organizations_router
from app.routes.v1.sessions import router as sessions_router
from app.routes.v1.source_snapshots import router as source_snapshots_router
from app.routes.v1.storage_bindings import router as storage_bindings_router

router = APIRouter(prefix=PUBLIC_API_PREFIX)
router.include_router(auth_router)
router.include_router(organizations_router)
router.include_router(billing_router)
router.include_router(credentials_router)
router.include_router(storage_bindings_router)
router.include_router(agents_router)
router.include_router(agents_user_router)
router.include_router(source_snapshots_router)
router.include_router(sessions_router)
router.include_router(messages_router)
router.include_router(files_router)
router.include_router(costs_router)
router.include_router(admin_router)
