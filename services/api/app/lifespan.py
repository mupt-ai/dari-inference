"""Application lifespan for startup and shutdown behavior."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import FastAPI

from app.constants import PUBLIC_API_PREFIX
from app.settings import Settings

logger = logging.getLogger(__name__)


def create_lifespan(settings: Settings):
    """Build a lifespan handler bound to the resolved application settings."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.settings = settings
        logger.info(
            "service.startup",
            extra={
                "app_env": settings.app_env,
                "api_prefix": PUBLIC_API_PREFIX,
            },
        )
        yield
        logger.info("service.shutdown", extra={"app_env": settings.app_env})

    return lifespan
