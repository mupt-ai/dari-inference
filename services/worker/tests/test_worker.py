from __future__ import annotations

import asyncio
from threading import Thread
from unittest.mock import AsyncMock, patch

import pytest

import app.worker as worker_module
from app.health import HealthState
from app.settings import Settings


@pytest.mark.asyncio
async def test_main_marks_worker_ready_while_running() -> None:
    health_state: HealthState | None = None
    worker_entered = asyncio.Event()
    worker_release = asyncio.Event()

    class FakeWorker:
        async def run(self) -> None:
            worker_entered.set()
            await worker_release.wait()

    def fake_start_health_server(port: int, state: HealthState) -> Thread:
        del port
        nonlocal health_state
        health_state = state
        return Thread()

    settings = Settings(
        app_env="test",
        health_port=18080,
        temporal_address="localhost:7233",
        temporal_namespace="default",
    )

    with (
        patch.object(
            worker_module,
            "connect_temporal_client",
            AsyncMock(return_value=object()),
        ),
        patch.object(worker_module, "start_health_server", side_effect=fake_start_health_server),
        patch.object(worker_module, "Worker", return_value=FakeWorker()),
    ):
        task = asyncio.create_task(worker_module.main(settings))
        await worker_entered.wait()
        await asyncio.sleep(0)

        assert health_state is not None
        assert health_state.is_ready() is True

        worker_release.set()
        await task

    assert health_state.is_ready() is False
