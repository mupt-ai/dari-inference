from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from temporalio.exceptions import WorkflowAlreadyStartedError

from app.temporal import InMemoryTemporalClient, start_or_signal_session_workflow
from tests.helpers import build_test_client, build_settings


def test_api_startup_uses_in_memory_temporal_client_in_tests() -> None:
    with build_test_client() as client:
        assert isinstance(client.app.state.temporal_client, InMemoryTemporalClient)


def test_api_startup_connects_temporal_client_when_configured(monkeypatch) -> None:
    connected_client = SimpleNamespace(name="temporal-client")

    async def fake_create_temporal_client(settings):  # noqa: ANN001
        assert settings.temporal_address == "temporal.example:7233"
        assert settings.temporal_namespace == "agents"
        return connected_client

    monkeypatch.setattr(
        "app.lifespan.create_temporal_client",
        fake_create_temporal_client,
    )

    with build_test_client(
        temporal_address="temporal.example:7233",
        temporal_namespace="agents",
    ) as client:
        assert client.app.state.temporal_client is connected_client


def test_api_startup_fails_when_temporal_connection_fails(monkeypatch) -> None:
    async def fake_create_temporal_client(settings):  # noqa: ANN001
        raise RuntimeError("temporal unavailable")

    monkeypatch.setattr(
        "app.lifespan.create_temporal_client",
        fake_create_temporal_client,
    )

    with pytest.raises(RuntimeError, match="temporal unavailable"):
        with build_test_client(
            temporal_address="temporal.example:7233",
            temporal_namespace="agents",
        ):
            pass


@pytest.mark.asyncio
async def test_start_or_signal_session_workflow_starts_missing_workflow() -> None:
    client = SimpleNamespace(start_workflow=AsyncMock(), get_workflow_handle=Mock())
    settings = build_settings()

    await start_or_signal_session_workflow(
        client,  # type: ignore[arg-type]
        settings=settings,
        session_id="sess_123",
    )

    client.start_workflow.assert_awaited_once()
    _, kwargs = client.start_workflow.await_args
    assert kwargs["id"] == "session:sess_123"
    assert kwargs["task_queue"] == "dari-sessions-test"
    client.get_workflow_handle.assert_not_called()


@pytest.mark.asyncio
async def test_start_or_signal_session_workflow_signals_existing_workflow() -> None:
    handle = SimpleNamespace(signal=AsyncMock())
    client = SimpleNamespace(
        start_workflow=AsyncMock(
            side_effect=WorkflowAlreadyStartedError(
                "session:sess_123", "session_workflow"
            )
        ),
        get_workflow_handle=Mock(return_value=handle),
    )
    settings = build_settings()

    await start_or_signal_session_workflow(
        client,  # type: ignore[arg-type]
        settings=settings,
        session_id="sess_123",
    )

    client.get_workflow_handle.assert_called_once_with("session:sess_123")
    handle.signal.assert_awaited_once()
