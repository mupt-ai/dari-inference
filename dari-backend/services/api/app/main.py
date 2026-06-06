"""FastAPI app factory for the Dari control-plane API."""

from __future__ import annotations

from typing import Optional

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from agent_host.observability import init_posthog, init_sentry

from app.constants import PUBLIC_API_PREFIX
from app.errors import install_exception_handlers
from app.lifespan import create_lifespan
from app.logging import configure_logging
from app.middleware.access_log import AccessLogMiddleware
from app.middleware.request_id import RequestIdMiddleware
from app.routes.dev import router as dev_router
from app.routes.health import router as health_router
from app.routes.internal import router as internal_router
from app.routes.v1 import router as v1_router
from app.settings import Settings, get_settings


def create_app(settings: Optional[Settings] = None) -> FastAPI:
    """Create and configure the API application instance."""
    resolved_settings = settings or get_settings()
    init_sentry(
        dsn=resolved_settings.sentry_dsn,
        environment=resolved_settings.dari_env,
        release=resolved_settings.sentry_release,
        service="api",
        traces_sample_rate=resolved_settings.sentry_traces_sample_rate,
    )
    init_posthog(
        api_key=resolved_settings.posthog_api_key,
        host=resolved_settings.posthog_host,
    )
    configure_logging(resolved_settings)

    app = FastAPI(
        title=resolved_settings.api_title,
        version=resolved_settings.api_version,
        docs_url="/docs" if resolved_settings.docs_enabled else None,
        redoc_url=None,
        openapi_url=(
            f"{PUBLIC_API_PREFIX}/openapi.json"
            if resolved_settings.openapi_enabled
            else None
        ),
        lifespan=create_lifespan(resolved_settings),
    )
    app.state.settings = resolved_settings

    if resolved_settings.cors_allow_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=resolved_settings.cors_allow_origins,
            allow_credentials=False,
            allow_methods=["*"],
            allow_headers=["*"],
            expose_headers=[resolved_settings.request_id_header],
        )

    install_exception_handlers(app)

    app.add_middleware(
        RequestIdMiddleware,
        header_name=resolved_settings.request_id_header,
    )
    app.add_middleware(AccessLogMiddleware)

    app.include_router(health_router)
    app.include_router(internal_router)
    app.include_router(v1_router)
    app.include_router(dev_router)
    return app
