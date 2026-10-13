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
        "pool_size": resolved_settings.pool_size,
        "max_overflow": resolved_settings.max_overflow,
        "pool_timeout": resolved_settings.pool_timeout,
        **kwargs,
    }
    return create_async_engine(resolved_settings.async_url, **engine_kwargs)


def build_async_session_factory(
    bind: AsyncEngine, **kwargs: Any
) -> async_sessionmaker[AsyncSession]:
    """Create an async session factory bound to an existing engine."""
    session_kwargs = {
        "bind": bind,
        "expire_on_commit": False,
        **kwargs,
    }
    return async_sessionmaker(**session_kwargs)
