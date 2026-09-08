from __future__ import annotations

from types import SimpleNamespace

from fastapi import FastAPI
import pytest

from app import lifespan as lifespan_module
from tests.helpers import build_settings


@pytest.mark.asyncio
async def test_startup_initialization_failure_disposes_the_engine(
    monkeypatch,
) -> None:
    disposed: list[str] = []

    class FakeEngine:
        async def dispose(self) -> None:
            disposed.append("engine")

    dependencies = SimpleNamespace(engine=FakeEngine())

    async def build_dependencies(settings):
        del settings
        return dependencies

    async def fail_initialization(settings, *, engine) -> None:
        del settings, engine
        raise RuntimeError("database initialization failed")

    monkeypatch.setattr(
        lifespan_module,
        "build_api_dependencies",
        build_dependencies,
    )
    monkeypatch.setattr(
        lifespan_module,
        "initialize_database_if_needed",
        fail_initialization,
    )
    monkeypatch.setattr(lifespan_module, "shutdown_posthog", lambda: None)

    app = FastAPI()
    with pytest.raises(RuntimeError, match="database initialization failed"):
        async with lifespan_module.create_lifespan(build_settings())(app):
            raise AssertionError("lifespan should not yield")

    assert disposed == ["engine"]
