from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
from temporalio.exceptions import WorkflowAlreadyStartedError

from agent_host.contracts import DEFAULT_SESSION_IDLE_TIMEOUT_SECONDS
from app.temporal import (
    DisabledTemporalClient,
    InMemoryTemporalClient,
    TemporalNotConfiguredError,
    build_in_memory_session_signal_handler,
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
    workflow_input = args[1]
    assert workflow_input.idle_timeout_seconds == DEFAULT_SESSION_IDLE_TIMEOUT_SECONDS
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


@pytest.mark.asyncio
async def test_in_memory_handler_reraises_programming_errors() -> None:
    message_service = SimpleNamespace(
        start_next_queued_message=AsyncMock(
            return_value=SimpleNamespace(id="msg_1", parts=[])
        ),
        complete_processed_message=AsyncMock(),
    )

    class _FakeSession:
        async def __aenter__(self) -> "_FakeSession":
            return self

        async def __aexit__(self, *exc: object) -> None:
            return None

    session_factory = Mock(return_value=_FakeSession())
    runtime_resolver = SimpleNamespace(build_sandbox_environment=AsyncMock())

    handler = build_in_memory_session_signal_handler(
        session_factory=session_factory,  # type: ignore[arg-type]
        message_service=message_service,  # type: ignore[arg-type]
        runtime_environment_resolver=runtime_resolver,  # type: ignore[arg-type]
    )

    with (
        patch(
            "app.temporal._process_in_memory_pi_message",
            AsyncMock(side_effect=TypeError("programmer error")),
        ),
        pytest.raises(TypeError, match="programmer error"),
    ):
        await handler("sess_123", "wake", None)
