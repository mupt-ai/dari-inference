"""Versioned route groups for the public API surface."""

from __future__ import annotations

from fastapi import APIRouter

from app.constants import PUBLIC_API_PREFIX
from app.routes.v1.admin.views import router as admin_router
from app.routes.v1.auth.views import router as auth_router
from app.routes.v1.agents.user_views import router as agents_user_router
from app.routes.v1.agents.views import router as agents_router
from app.routes.v1.billing.views import router as billing_router
from app.routes.v1.costs.views import router as costs_router
from app.routes.v1.credentials.views import router as credentials_router
from app.routes.v1.evals.views import router as evals_router
from app.routes.v1.files.views import router as files_router
from app.routes.v1.messages.views import router as messages_router
from app.routes.v1.organizations.views import router as organizations_router
from app.routes.v1.routing.views import router as model_router
from app.routes.v1.session_batches.views import router as session_batches_router
from app.routes.v1.sessions.views import router as sessions_router
from app.routes.v1.source_snapshots.views import router as source_snapshots_router
from app.routes.v1.storage_bindings.views import router as storage_bindings_router

router = APIRouter(prefix=PUBLIC_API_PREFIX)
router.include_router(auth_router)
router.include_router(organizations_router)
router.include_router(billing_router)
router.include_router(credentials_router)
router.include_router(storage_bindings_router)
router.include_router(model_router)
router.include_router(evals_router)
router.include_router(agents_router)
router.include_router(agents_user_router)
router.include_router(source_snapshots_router)
router.include_router(session_batches_router)
router.include_router(sessions_router)
router.include_router(messages_router)
router.include_router(files_router)
router.include_router(costs_router)
router.include_router(admin_router)
