"""Alembic environment configuration for the Dari backend."""

from __future__ import annotations

import importlib
from logging.config import fileConfig
from pathlib import Path
import sys

from alembic import context
from sqlalchemy import engine_from_config, pool


def _prepend_source_roots() -> None:
    """Make the shared namespace packages importable for Alembic."""
    repo_root = Path(__file__).resolve().parents[3]
    source_roots = [
        repo_root / "libs/db/src",
        repo_root / "libs/application/src",
        repo_root / "libs/contracts/src",
        repo_root / "libs/domain/src",
        repo_root / "libs/execution/src",
    ]
    for source_root in reversed(source_roots):
        source_path = str(source_root)
        if source_path not in sys.path:
            sys.path.insert(0, source_path)


_prepend_source_roots()

db_module = importlib.import_module("agent_host.db")
DbSettings = db_module.DbSettings
metadata = db_module.metadata

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = metadata


def get_database_url() -> str:
    """Resolve the sync database URL Alembic should use."""
    return DbSettings.from_env().alembic_url


def run_migrations_offline() -> None:
    """Run migrations without an active database connection."""
    context.configure(
        url=get_database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations using a real database connection."""
    configuration = config.get_section(config.config_ini_section, {})
    configuration["sqlalchemy.url"] = get_database_url()

    connectable = engine_from_config(
        configuration,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
        )

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
