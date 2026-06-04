"""FastAPI app factory for the Dari routing service."""

from __future__ import annotations

from typing import Optional

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.core.pi_executor import PiChatExecutor, default_pi_chat_runner_path
from app.errors import install_exception_handlers
from app.logging import configure_logging
from app.middleware.access_log import AccessLogMiddleware
from app.middleware.request_id import RequestIdMiddleware
from app.routes.health import router as health_router
from app.routes.v1 import router as v1_routes
from app.settings import Settings, get_settings


def create_app(settings: Optional[Settings] = None) -> FastAPI:
    """Create and configure the routing application instance."""
    resolved_settings = settings or get_settings()
    configure_logging(resolved_settings)

    app = FastAPI(
        title=resolved_settings.api_title,
        version=resolved_settings.api_version,
        docs_url="/docs" if resolved_settings.docs_enabled else None,
        redoc_url=None,
        openapi_url="/v1/openapi.json" if resolved_settings.openapi_enabled else None,
    )
    app.state.settings = resolved_settings
    app.state.pi_chat_executor = PiChatExecutor(
        runner_path=default_pi_chat_runner_path(),
        pi_ai_import=resolved_settings.pi_ai_import,
        timeout_seconds=resolved_settings.pi_runner_timeout_seconds,
    )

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
    app.include_router(v1_routes, prefix="/api/v1")
    app.include_router(v1_routes, prefix="/v1")
    return app
