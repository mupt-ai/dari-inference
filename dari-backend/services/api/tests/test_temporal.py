from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
from temporalio.exceptions import WorkflowAlreadyStartedError

from agent_host.application import MessageProcessingResult
from agent_host.contracts import (
    AgentManifest,
    DEFAULT_SESSION_IDLE_TIMEOUT_SECONDS,
    ExternalToolResultSignal,
)
from app.temporal import (
    DisabledTemporalClient,
    InMemoryTemporalClient,
    TemporalNotConfiguredError,
    _first_text_part,
    _load_session_manifest,
    _process_in_memory_pi_message,
    build_in_memory_session_signal_handler,
    create_temporal_client,
    signal_external_tool_result,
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
async def test_create_temporal_client_rejects_temporal_backend_without_config() -> None:
    settings = SimpleNamespace(
        temporal_client_backend="temporal",
        temporal_configured=False,
        temporal_address=None,
        temporal_namespace=None,
        temporal_api_key=None,
    )

    with pytest.raises(RuntimeError, match="TEMPORAL_ADDRESS"):
        await create_temporal_client(settings)  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_create_temporal_client_connects_when_configured(monkeypatch) -> None:
    connected = SimpleNamespace(name="connected")
    captured: dict[str, object] = {}
    settings = SimpleNamespace(
        temporal_client_backend="temporal",
        temporal_configured=True,
        temporal_address="temporal.example:7233",
        temporal_namespace="agents",
        temporal_api_key="temporal-key",
    )

    async def fake_connect_temporal_client(**kwargs: object) -> object:
        captured.update(kwargs)
        return connected

    monkeypatch.setattr(
        "app.temporal.connect_temporal_client",
        fake_connect_temporal_client,
    )

    client = await create_temporal_client(settings)  # type: ignore[arg-type]

    assert client is connected
    assert captured == {
        "address": "temporal.example:7233",
        "namespace": "agents",
        "api_key": "temporal-key",
    }


@pytest.mark.asyncio
async def test_in_memory_temporal_client_signal_paths() -> None:
    seen: list[tuple[str, str, object]] = []

    async def signal_handler(
        workflow_id: str,
        signal_name: str,
        signal_arg: object,
    ) -> None:
        seen.append((workflow_id, signal_name, signal_arg))

    client = InMemoryTemporalClient()
    await client.start_workflow("workflow", object(), id="wf_1", task_queue="queue")
    with pytest.raises(WorkflowAlreadyStartedError):
        await client.start_workflow("workflow", object(), id="wf_1", task_queue="queue")

    await client.get_workflow_handle("wf_1").signal("ignored", {"ok": True})
    assert seen == []

    client.set_signal_handler(signal_handler)
    signal = ExternalToolResultSignal(
        session_id="sess_123",
        message_id="msg_1",
        tool_call_id="call_1",
        result={"ok": True},
        is_error=False,
    )

    await signal_external_tool_result(client, session_id="sess_123", signal=signal)

    assert seen == [("sess_123", "external_tool_result", signal)]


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


@pytest.mark.asyncio
async def test_in_memory_signal_handler_ignores_other_signals_and_records_failures() -> (
    None
):
    message = SimpleNamespace(id="msg_1", parts=[])
    message_service = SimpleNamespace(
        start_next_queued_message=AsyncMock(side_effect=[message, None]),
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

    await handler("sess_123", "other_signal", None)
    message_service.start_next_queued_message.assert_not_awaited()

    with patch(
        "app.temporal._process_in_memory_pi_message",
        AsyncMock(side_effect=RuntimeError("domain failure")),
    ):
        await handler("sess_123", "wake", None)

    completed = message_service.complete_processed_message.await_args.kwargs["result"]
    assert completed == MessageProcessingResult(
        status="failed",
        output={"error": {"message": "domain failure"}},
    )


@pytest.mark.asyncio
async def test_process_in_memory_pi_message_failure_and_manifest_helpers() -> None:
    class _FakeSession:
        def __init__(
            self, *, session_record: object | None, version: object | None
        ) -> None:
            self._session_record = session_record
            self._version = version

        async def __aenter__(self) -> "_FakeSession":
            return self

        async def __aexit__(self, *exc: object) -> None:
            return None

        async def get(self, model: object, key: str) -> object | None:
            if key == "sess_missing":
                return None
            if key == "sess_missing_version":
                return SimpleNamespace(version_id="ver_missing")
            if key == "ver_missing":
                return None
            if key == "sess_123":
                return SimpleNamespace(version_id="ver_123")
            if key == "ver_123":
                return SimpleNamespace(
                    manifest_json={
                        "name": "support-agent",
                        "harness": "pi",
                        "instructions": {"system": "prompts/system.md"},
                        "llm": {"model": "openai/gpt-5.5"},
                        "built_in_tools": [],
                        "custom_tools": [],
                    }
                )
            raise AssertionError(f"unexpected lookup {model!r} {key!r}")

    def session_factory() -> _FakeSession:
        return _FakeSession(session_record=None, version=None)

    with pytest.raises(RuntimeError, match="Unknown session"):
        await _load_session_manifest(session_factory, "sess_missing")  # type: ignore[arg-type]
    with pytest.raises(RuntimeError, match="missing version"):
        await _load_session_manifest(session_factory, "sess_missing_version")  # type: ignore[arg-type]
    manifest = await _load_session_manifest(session_factory, "sess_123")  # type: ignore[arg-type]
    assert isinstance(manifest, AgentManifest)

    runtime_resolver = SimpleNamespace(
        build_sandbox_environment=AsyncMock(side_effect=RuntimeError("sandbox failed")),
        resolve_llm_api_key=AsyncMock(),
    )
    result = await _process_in_memory_pi_message(
        session_factory,  # type: ignore[arg-type]
        session_id="sess_123",
        message=SimpleNamespace(parts=[{"type": "text", "text": "hello"}]),
        runtime_environment_resolver=runtime_resolver,  # type: ignore[arg-type]
    )
    assert result.status == "failed"
    assert result.output == {"error": {"message": "sandbox failed"}}

    assert _first_text_part([{"type": "image", "url": "x"}]) == "No text provided."
