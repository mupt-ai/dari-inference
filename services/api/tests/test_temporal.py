from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from temporalio.exceptions import WorkflowAlreadyStartedError

from app.temporal import (
    DisabledTemporalClient,
    InMemoryTemporalClient,
    TemporalNotConfiguredError,
    create_temporal_client,
    start_or_signal_session_workflow,
)
from tests.helpers import build_test_client, build_settings


def test_api_startup_uses_in_memory_temporal_client_in_tests() -> None:
    with build_test_client() as client:
        assert isinstance(client.app.state.temporal_client, InMemoryTemporalClient)


def test_api_startup_connects_temporal_client_when_configured(monkeypatch) -> None:
    connected_client = SimpleNamespace(name="temporal-client")

    async def fake_create_temporal_client(settings, **kwargs):  # noqa: ANN001
        del kwargs
        assert settings.temporal_address == "temporal.example:7233"
        assert settings.temporal_namespace == "agents"
        return connected_client

    monkeypatch.setattr(
        "app.bootstrap.create_temporal_client",
        fake_create_temporal_client,
    )

    with build_test_client(
        temporal_client_backend="temporal",
        temporal_address="temporal.example:7233",
        temporal_namespace="agents",
    ) as client:
        assert client.app.state.temporal_client is connected_client


def test_api_startup_fails_when_temporal_connection_fails(monkeypatch) -> None:
    async def fake_create_temporal_client(settings, **kwargs):  # noqa: ANN001
        del settings, kwargs
        raise RuntimeError("temporal unavailable")

    monkeypatch.setattr(
        "app.bootstrap.create_temporal_client",
        fake_create_temporal_client,
    )

    with pytest.raises(RuntimeError, match="temporal unavailable"):
        with build_test_client(
            temporal_client_backend="temporal",
            temporal_address="temporal.example:7233",
            temporal_namespace="agents",
        ):
            pass


@pytest.mark.asyncio
async def test_create_temporal_client_returns_disabled_client_without_config() -> None:
    client = await create_temporal_client(
        build_settings(
            temporal_client_backend="disabled",
            temporal_address=None,
            temporal_namespace=None,
        )
    )

    assert isinstance(client, DisabledTemporalClient)


@pytest.mark.asyncio
async def test_start_or_signal_session_workflow_starts_missing_workflow() -> None:
    handle = SimpleNamespace(signal=AsyncMock())
    client = SimpleNamespace(
        start_workflow=AsyncMock(),
        get_workflow_handle=Mock(return_value=handle),
    )
    settings = build_settings()

    await start_or_signal_session_workflow(
        client,  # type: ignore[arg-type]
        settings=settings,
        session_id="sess_123",
    )

    client.start_workflow.assert_awaited_once()
    args, kwargs = client.start_workflow.await_args
    assert args[1].pi_kernel_task_queue == "dari-pi-kernel-test"
    assert kwargs["id"] == "sess_123"
    assert kwargs["task_queue"] == "dari-sessions-test"
    client.get_workflow_handle.assert_called_once_with("sess_123")
    handle.signal.assert_awaited_once()


@pytest.mark.asyncio
async def test_start_or_signal_session_workflow_signals_existing_workflow() -> None:
    handle = SimpleNamespace(signal=AsyncMock())
    client = SimpleNamespace(
        start_workflow=AsyncMock(
            side_effect=WorkflowAlreadyStartedError("sess_123", "session_workflow")
        ),
        get_workflow_handle=Mock(return_value=handle),
    )
    settings = build_settings()

    await start_or_signal_session_workflow(
        client,  # type: ignore[arg-type]
        settings=settings,
        session_id="sess_123",
    )

    client.get_workflow_handle.assert_called_once_with("sess_123")
    handle.signal.assert_awaited_once()


@pytest.mark.asyncio
async def test_start_or_signal_session_workflow_rejects_disabled_temporal() -> None:
    with pytest.raises(TemporalNotConfiguredError):
        await start_or_signal_session_workflow(
            DisabledTemporalClient(),
            settings=build_settings(
                temporal_client_backend="disabled",
                temporal_address=None,
                temporal_namespace=None,
            ),
            session_id="sess_123",
        )
