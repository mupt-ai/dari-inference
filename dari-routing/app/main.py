"""FastAPI app factory for the Dari routing service."""

from __future__ import annotations

from typing import Optional

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from agent_host.db import build_async_engine, build_async_session_factory
from agent_host.observability import init_sentry
from app.auth import SupabaseJwtVerifier
from app.core.pi_executor import PiChatExecutor, default_pi_chat_runner_path
from app.errors import install_exception_handlers
from app.logging import configure_logging
from app.middleware.access_log import AccessLogMiddleware
from app.middleware.request_body_limit import RequestBodyLimitMiddleware
from app.middleware.request_id import RequestIdMiddleware
from app.routes.health import router as health_router
from app.routes.v1 import router as v1_routes
from app.services.generations import RoutingGenerationRecorder
from app.services.routing_keys import RoutingApiKeyService
from app.settings import Settings, get_settings


def create_app(settings: Optional[Settings] = None) -> FastAPI:
    """Create and configure the routing application instance."""
    resolved_settings = settings or get_settings()
    init_sentry(
        dsn=resolved_settings.sentry_dsn,
        environment=resolved_settings.dari_env,
        release=resolved_settings.sentry_release,
        service="routing",
        traces_sample_rate=resolved_settings.sentry_traces_sample_rate,
    )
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
    app.state.routing_api_key_service = RoutingApiKeyService()
    app.state.routing_generation_recorder = RoutingGenerationRecorder()

    if resolved_settings.database_configured:
        engine = build_async_engine(resolved_settings.db_settings())
        app.state.db_engine = engine
        app.state.db_session_factory = build_async_session_factory(engine)
    elif resolved_settings.routing_auth_required:
        raise RuntimeError(
            "Database configuration is required when DARI_ROUTING_AUTH_REQUIRED=true."
        )

    if resolved_settings.supabase_configured:
        app.state.supabase_jwt_verifier = SupabaseJwtVerifier(resolved_settings)

    if resolved_settings.cors_allow_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=resolved_settings.cors_allow_origins,
            allow_credentials=False,
            allow_methods=["*"],
            allow_headers=["*"],
            expose_headers=[resolved_settings.request_id_header, "X-Generation-Id"],
        )

    install_exception_handlers(app)

    app.add_middleware(
        RequestBodyLimitMiddleware,
        max_body_bytes=resolved_settings.max_request_body_bytes,
    )
    app.add_middleware(
        RequestIdMiddleware,
        header_name=resolved_settings.request_id_header,
    )
    app.add_middleware(AccessLogMiddleware)

    app.include_router(health_router)
    app.include_router(v1_routes, prefix="/api/v1")
    app.include_router(v1_routes, prefix="/v1")
    return app
