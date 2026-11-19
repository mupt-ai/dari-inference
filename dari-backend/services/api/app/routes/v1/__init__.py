"""Versioned route groups for the public API surface."""

from __future__ import annotations

from fastapi import APIRouter

from app.constants import PUBLIC_API_PREFIX
from app.routes.v1.admin.views import router as admin_router
from app.routes.v1.auth.views import router as auth_router
from app.routes.v1.billing.views import router as billing_router
from app.routes.v1.costs.views import router as costs_router
from app.routes.v1.credentials.views import router as credentials_router
from app.routes.v1.evals.views import router as evals_router
from app.routes.v1.organizations.views import router as organizations_router
from app.routes.v1.organizations.agent_preferences import (
    router as agent_preferences_router,
)
from app.routes.v1.organizations.link import router as link_router
from app.routes.v1.organizations.link import sign_in_router as link_sign_in_router
from app.routes.v1.routing.views import router as model_router
from app.routes.v1.routing.experimental import public_router as router_templates_router
from app.routes.v1.routing.experimental import router as experimental_router
from app.routes.v1.routing.specs import router as router_specs_router

router = APIRouter(prefix=PUBLIC_API_PREFIX)

# Core platform/account surfaces.
router.include_router(auth_router)
router.include_router(organizations_router)
router.include_router(agent_preferences_router)
router.include_router(billing_router)
router.include_router(credentials_router)
router.include_router(link_router)
router.include_router(link_sign_in_router)
router.include_router(costs_router)
router.include_router(admin_router)

# Router product surfaces.
router.include_router(model_router)
router.include_router(experimental_router)
router.include_router(router_templates_router)
router.include_router(router_specs_router)
router.include_router(evals_router)
