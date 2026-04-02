"""Async SQLAlchemy engine and session factory helpers."""

from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from .settings import DbSettings


def build_async_engine(
    settings: DbSettings | None = None, **kwargs: Any
) -> AsyncEngine:
    """Create an async SQLAlchemy engine from environment-backed settings."""
    resolved_settings = settings or DbSettings.from_env()
    engine_kwargs = {
        "pool_pre_ping": True,
        **kwargs,
    }
    return create_async_engine(resolved_settings.async_url, **engine_kwargs)


def build_async_session_factory(
    settings: DbSettings | None = None, **kwargs: Any
) -> async_sessionmaker[AsyncSession]:
    """Create an async session factory bound to the configured engine."""
    bind = kwargs.pop("bind", None)
    engine = bind or build_async_engine(settings)

    session_kwargs = {
        "bind": engine,
        "expire_on_commit": False,
        **kwargs,
    }
    return async_sessionmaker(**session_kwargs)
