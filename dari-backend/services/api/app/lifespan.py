"""Application lifespan for startup and shutdown behavior."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import FastAPI

from agent_host.observability import shutdown_posthog

from app.bootstrap import (
    apply_app_state,
    build_api_dependencies,
    close_api_dependencies,
    initialize_database_if_needed,
)
from app.constants import PUBLIC_API_PREFIX
from app.settings import Settings

logger = logging.getLogger(__name__)


def create_lifespan(settings: Settings):
    """Build a lifespan handler bound to the resolved application settings."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        dependencies = await build_api_dependencies(settings)
        try:
            await initialize_database_if_needed(settings, engine=dependencies.engine)
            apply_app_state(app, settings=settings, dependencies=dependencies)
            logger.info(
                "service.startup",
                extra={
                    "api_prefix": PUBLIC_API_PREFIX,
                    "credential_encryption_configured": (
                        settings.credential_encryption_configured
                    ),
                    "credentials_cipher_backend": settings.credentials_cipher_backend,
                    "database_backend": settings.database_backend,
                    "reload": settings.reload,
                    "object_store_backend": settings.object_store_backend,
                    "supabase_configured": settings.supabase_configured,
                },
            )
            yield
        finally:
            try:
                shutdown_posthog()
            finally:
                await close_api_dependencies(dependencies)
                logger.info(
                    "service.shutdown",
                    extra={"database_backend": settings.database_backend},
                )

    return lifespan
