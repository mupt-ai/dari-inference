"""Application lifespan for startup and shutdown behavior."""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import FastAPI

from app.bootstrap import (
    apply_app_state,
    build_api_dependencies,
    initialize_database_if_needed,
)
from app.constants import PUBLIC_API_PREFIX
from app.settings import Settings
from app.temporal import DisabledTemporalClient

logger = logging.getLogger(__name__)


def create_lifespan(settings: Settings):
    """Build a lifespan handler bound to the resolved application settings."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        dependencies = await build_api_dependencies(settings)
        await initialize_database_if_needed(settings, engine=dependencies.engine)
        temporal_client = dependencies.temporal_client
        if isinstance(temporal_client, DisabledTemporalClient):
            logger.warning(
                "service.temporal_disabled",
                extra={"temporal_client_backend": settings.temporal_client_backend},
            )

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
                "file_bucket": settings.file_bucket,
                "file_upload_max_size_bytes": settings.file_upload_max_size_bytes,
                "reload": settings.reload,
                "runtime_image_builder_backend": (
                    settings.runtime_image_builder_backend
                ),
                "sandbox_timeout_seconds": settings.sandbox_timeout_seconds,
                "runtime_image_repository_url": settings.runtime_image_repository_url,
                "source_snapshot_store_backend": settings.source_snapshot_store_backend,
                "source_snapshot_bucket": settings.source_snapshot_bucket,
                "supabase_configured": settings.supabase_configured,
                "temporal_client_backend": settings.temporal_client_backend,
                "temporal_configured": settings.temporal_configured,
                "temporal_task_queue": settings.temporal_task_queue,
            },
        )
        yield
        await dependencies.engine.dispose()
        if (
            settings.database_backend == "sqlite_memory"
            or settings.temporal_client_backend == "in_memory"
        ):
            await asyncio.sleep(0)
        logger.info(
            "service.shutdown",
            extra={
                "database_backend": settings.database_backend,
                "temporal_client_backend": settings.temporal_client_backend,
            },
        )

    return lifespan
