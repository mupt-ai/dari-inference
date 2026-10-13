"""Database configuration helpers."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Mapping, Self

from sqlalchemy.engine import URL, make_url

DEFAULT_DATABASE_PORT = 5432


@dataclass(frozen=True, slots=True)
class DbSettings:
    """Environment-backed database settings."""

    database_url: str | None = None
    host: str | None = None
    port: int = DEFAULT_DATABASE_PORT
    name: str | None = None
    user: str | None = None
    password: str | None = None
    pool_size: int = 10
    max_overflow: int = 0
    pool_timeout: float = 1.0

    def __post_init__(self) -> None:
        if self.pool_size < 1:
            raise ValueError("DATABASE_POOL_SIZE must be positive (0 is unbounded).")
        if self.max_overflow < 0:
            raise ValueError("DATABASE_MAX_OVERFLOW must be nonnegative.")
        if not 0 < self.pool_timeout <= 3:
            raise ValueError("DATABASE_POOL_TIMEOUT must be in (0, 3] seconds.")

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> Self:
        """Build settings from an environment mapping."""
        values = os.environ if environ is None else environ

        raw_port = _clean(values.get("DATABASE_PORT"))
        if raw_port is None:
            port = DEFAULT_DATABASE_PORT
        else:
            try:
                port = int(raw_port)
            except ValueError as exc:
                raise ValueError(
                    f"DATABASE_PORT must be an integer, received {raw_port!r}."
                ) from exc

        return cls(
            database_url=_clean(values.get("DATABASE_URL")),
            host=_clean(values.get("DATABASE_HOST")),
            port=port,
            name=_clean(values.get("DATABASE_NAME")),
            user=_clean(values.get("DATABASE_USER")),
            password=_clean(values.get("DATABASE_PASSWORD")),
            pool_size=int(_clean(values.get("DATABASE_POOL_SIZE")) or "10"),
            max_overflow=int(_clean(values.get("DATABASE_MAX_OVERFLOW")) or "0"),
            pool_timeout=float(_clean(values.get("DATABASE_POOL_TIMEOUT")) or "1"),
        )

    @property
    def async_url(self) -> str:
        """Return the runtime database URL."""
        return self._build_url("postgresql+asyncpg")

    @property
    def alembic_url(self) -> str:
        """Return the sync migration database URL."""
        return self._build_url("postgresql+psycopg")

    def _build_url(self, drivername: str) -> str:
        if self.database_url is not None:
            return (
                make_url(self.database_url)
                .set(drivername=drivername)
                .render_as_string(hide_password=False)
            )

        missing = [
            env_name
            for env_name, value in (
                ("DATABASE_HOST", self.host),
                ("DATABASE_NAME", self.name),
                ("DATABASE_USER", self.user),
                ("DATABASE_PASSWORD", self.password),
            )
            if value is None
        ]
        if missing:
            missing_text = ", ".join(missing)
            raise ValueError(
                "Missing database configuration. Set DATABASE_URL or provide "
                f"{missing_text}."
            )

        return URL.create(
            drivername=drivername,
            username=self.user,
            password=self.password,
            host=self.host,
            port=self.port,
            database=self.name,
        ).render_as_string(hide_password=False)


def _clean(value: str | None) -> str | None:
    if value is None:
        return None

    stripped = value.strip()
    return stripped or None
