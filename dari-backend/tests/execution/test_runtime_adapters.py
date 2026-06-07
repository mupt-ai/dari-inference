from __future__ import annotations

from http.client import HTTPMessage
import io

import pytest

from dataclasses import replace
from types import SimpleNamespace

from agent_host.contracts import (
    PreparedSessionExecution,
    RuntimeCustomServerConfig,
    RuntimeExternalCustomTool,
    RuntimeHostCustomTool,
    RuntimeManagedSkill,
    RuntimeAdvanceRequest,
    RuntimeAdvanceResult,
    RuntimeAdvanceState,
    RuntimeStateRef,
    SessionTurnEvent,
    build_custom_runtime_advance_payload,
    parse_custom_runtime_advance_response,
)
from agent_host.execution.runtime import (
    custom_runtime_server as custom_runtime_server_module,
)
from agent_host.execution.runtime.custom_runtime_server import (
    CustomRuntimeServerAdapter,
)
from agent_host.execution.runtime.pi_router import PiRuntimeAdapter
from agent_host.execution.sandboxes.backends import SessionSandboxAcquireResult


class FakeRuntimeEnvironmentResolver:
    async def build_sandbox_environment(self, session_id: str) -> dict[str, str]:
        assert session_id == "sess_123"
        return {"OPENAI_API_KEY": "sk-test"}


class FakeSandbox:
    backend_name = "local"

    def __init__(self) -> None:
        self.commands: list[dict[str, object]] = []

    def get_host(self, port: int) -> str:
        assert port == 8787
        return "localhost:43001"

    async def run_command(
        self,
        *,
        command: tuple[str, ...],
        envs: dict[str, str],
        timeout_seconds: float,
    ):
        self.commands.append(
            {
                "command": command,
                "envs": envs,
                "timeout_seconds": timeout_seconds,
            }
        )
        return type(
            "CommandResult",
            (),
            {"exit_code": 0, "stdout": "", "stderr": "", "error": None},
        )()


class FakeSessionSandboxManager:
    def __init__(self, sandbox: FakeSandbox) -> None:
        self.sandbox = sandbox
        self.calls: list[tuple[PreparedSessionExecution, dict[str, str]]] = []

    async def acquire_for_prepared_execution(
        self,
        prepared: PreparedSessionExecution,
        *,
        runtime_environment: dict[str, str],
    ) -> SessionSandboxAcquireResult:
        self.calls.append((prepared, runtime_environment))
        return SessionSandboxAcquireResult(
            session_sandbox_id="ssbx_123",
            sandbox=self.sandbox,
            provisioned=False,
        )


def _prepared() -> PreparedSessionExecution:
    return PreparedSessionExecution(
        session_id="sess_123",
        message_id="msg_123",
        attempt=2,
        version_id="ver_123",
        harness_kind="customRuntimeServer",
        harness_protocol="dari-runtime-v1",
        custom_server=RuntimeCustomServerConfig(
            command="python -m agent.runtime_server",
            port=8787,
            health_path="/health",
            advance_path="/runtime/advance",
        ),
        built_in_tool_names=("read", "bash"),
        message_parts=[{"type": "text", "text": "hello"}],
        version_runtime_metadata_json={
            "agent_host": {
                "execution_backend": "worker",
                "managed_resources": {
                    "tool_profile": {"builtin_tools": ["read", "bash"]}
                },
            }
        },
        llm_config_json={"model": "openai/gpt-5.5"},
        host_custom_tools=(
            RuntimeHostCustomTool(
                name="summarize",
                description="Summarize a file.",
                input_schema_json={
                    "type": "object",
                    "properties": {"path": {"type": "string"}},
                },
                runtime="python",
                handler="tools/summarize/tool.py:main",
                timeout_seconds=20,
            ),
        ),
        external_custom_tools=(
            RuntimeExternalCustomTool(
                name="ticket_lookup",
                description="Look up a customer ticket.",
                input_schema_json={
                    "type": "object",
                    "properties": {"id": {"type": "string"}},
                },
                output_schema_json={"type": "object"},
                timeout_seconds=30,
            ),
        ),
        managed_skills=(
            RuntimeManagedSkill(
                name="repo-style",
                description="Repository style guide.",
                location="skills/repo-style/SKILL.md",
                base_dir="skills/repo-style",
                content="Use concise prose.",
            ),
        ),
    )


@pytest.mark.asyncio
async def test_custom_runtime_server_adapter_starts_server_and_normalizes_response(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    health_results = [False, True]
    posts: list[dict[str, object]] = []

    def fake_get_ok(base_url: str, path: str, timeout_seconds: int) -> bool:
        assert base_url == "http://localhost:43001"
        assert path == "/health"
        assert timeout_seconds == 5
        return health_results.pop(0)

    def fake_post_json(
        base_url: str,
        path: str,
        payload: dict[str, object],
        timeout_seconds: int,
    ) -> dict[str, object]:
        posts.append(
            {
                "base_url": base_url,
                "path": path,
                "payload": payload,
                "timeout_seconds": timeout_seconds,
            }
        )
        return {
            "state": {
                "json": {"thread_id": "thread_123"},
                "schema_version": 3,
            },
            "events": [{"type": "agent.progress", "data": {"step": 1}}],
            "action": {"type": "wait_for_user"},
        }

    monkeypatch.setattr(custom_runtime_server_module, "_get_ok", fake_get_ok)
    monkeypatch.setattr(custom_runtime_server_module, "_post_json", fake_post_json)
    sandbox = FakeSandbox()
    manager = FakeSessionSandboxManager(sandbox)
    adapter = CustomRuntimeServerAdapter(
        session_sandbox_manager=manager,
        runtime_environment_resolver=FakeRuntimeEnvironmentResolver(),
        timeout_seconds=30,
    )

    result = await adapter.advance(
        prepared=_prepared(),
        request=RuntimeAdvanceRequest(
            state=RuntimeAdvanceState(
                session_id="sess_123",
                message_id="msg_123",
                attempt=2,
                state_ref=RuntimeStateRef(
                    state_json={"thread_id": "thread_prev"},
                    schema_version=2,
                ),
            ),
            input_json={"type": "user_message", "message": []},
        ),
    )

    assert manager.calls[0][1] == {"OPENAI_API_KEY": "sk-test"}
    assert sandbox.commands[0]["envs"] == {
        "OPENAI_API_KEY": "sk-test",
        "PORT": "43001",
        "DARI_CUSTOM_RUNTIME_SERVER_PORT": "43001",
        "DARI_CUSTOM_RUNTIME_SERVER_MANIFEST_PORT": "8787",
        "DARI_CUSTOM_RUNTIME_SERVER_HEALTH_PATH": "/health",
        "DARI_CUSTOM_RUNTIME_SERVER_ADVANCE_PATH": "/runtime/advance",
    }
    assert sandbox.commands[0]["command"] == (
        "bash",
        "-lc",
        "mkdir -p .dari/custom-runtime-server && (nohup python -m agent.runtime_server "
        "< /dev/null > .dari/custom-runtime-server/server.log 2>&1 & echo $! > "
        ".dari/custom-runtime-server/server.pid)",
    )
    assert posts == [
        {
            "base_url": "http://localhost:43001",
            "path": "/runtime/advance",
            "payload": {
                "protocol": "dari-runtime-v1",
                "session_id": "sess_123",
                "message_id": "msg_123",
                "attempt": 2,
                "input": {"type": "user_message", "message": []},
                "state_ref": {
                    "bucket": None,
                    "object_key": None,
                    "schema_version": 2,
                    "json": {"thread_id": "thread_prev"},
                },
                "llm": {"model": "openai/gpt-5.5"},
                "tools": [
                    {"kind": "built_in", "name": "read"},
                    {"kind": "built_in", "name": "bash"},
                    {
                        "kind": "host_custom",
                        "name": "summarize",
                        "description": "Summarize a file.",
                        "input_schema_json": {
                            "type": "object",
                            "properties": {"path": {"type": "string"}},
                        },
                        "runtime": "python",
                        "handler": "tools/summarize/tool.py:main",
                        "retries": None,
                        "retry_policy_json": None,
                        "timeout_seconds": 20,
                    },
                    {
                        "kind": "external_custom",
                        "name": "ticket_lookup",
                        "description": "Look up a customer ticket.",
                        "input_schema_json": {
                            "type": "object",
                            "properties": {"id": {"type": "string"}},
                        },
                        "output_schema_json": {"type": "object"},
                        "timeout_seconds": 30,
                    },
                ],
                "skills": [
                    {
                        "name": "repo-style",
                        "description": "Repository style guide.",
                        "location": "skills/repo-style/SKILL.md",
                        "base_dir": "skills/repo-style",
                        "content": "Use concise prose.",
                        "disable_model_invocation": False,
                    }
                ],
                "runtime_metadata": {
                    "agent_host": {
                        "execution_backend": "worker",
                        "managed_resources": {
                            "tool_profile": {"builtin_tools": ["read", "bash"]}
                        },
                    }
                },
            },
            "timeout_seconds": 30,
        }
    ]
    assert result.next_action_json == {"type": "wait_for_user"}
    assert result.state.state_ref is not None
    assert result.state.state_ref.state_json == {"thread_id": "thread_123"}
    assert result.state.state_ref.schema_version == 3
    assert result.events[0].event_type == "agent.progress"


@pytest.mark.asyncio
async def test_custom_runtime_server_adapter_skips_start_when_healthy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(custom_runtime_server_module, "_get_ok", lambda *_: True)
    monkeypatch.setattr(
        custom_runtime_server_module,
        "_post_json",
        lambda *_: {"action": {"type": "wait_for_user"}},
    )
    sandbox = FakeSandbox()
    adapter = CustomRuntimeServerAdapter(
        session_sandbox_manager=FakeSessionSandboxManager(sandbox),
        runtime_environment_resolver=FakeRuntimeEnvironmentResolver(),
    )

    result = await adapter.advance(
        prepared=_prepared(),
        request=RuntimeAdvanceRequest(
            state=RuntimeAdvanceState(
                session_id="sess_123",
                message_id="msg_123",
                attempt=2,
                state_ref=RuntimeStateRef(state_json={"existing": True}),
            ),
            input_json={"type": "user_message"},
        ),
    )

    assert sandbox.commands == []
    assert result.next_action_json == {"type": "wait_for_user"}
    assert result.state.state_ref == RuntimeStateRef(state_json={"existing": True})


@pytest.mark.asyncio
async def test_custom_runtime_server_start_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def always_unhealthy(**_: object) -> bool:
        return False

    sandbox = FakeSandbox()
    adapter = CustomRuntimeServerAdapter(
        session_sandbox_manager=FakeSessionSandboxManager(sandbox),
        runtime_environment_resolver=FakeRuntimeEnvironmentResolver(),
    )
    monkeypatch.setattr(adapter, "_healthcheck", always_unhealthy)

    class FailingSandbox(FakeSandbox):
        async def run_command(self, **_: object):
            return SimpleNamespace(
                exit_code=1,
                stdout="",
                stderr="boom",
                error=None,
            )

    server = custom_runtime_server_module._require_custom_server(_prepared())
    with pytest.raises(RuntimeError, match="Failed to start custom runtime server"):
        await adapter._ensure_server_started(
            sandbox=FailingSandbox(),
            server=server,
            runtime_environment={},
            base_url="http://localhost:43001",
            listen_port=43001,
        )

    with pytest.raises(RuntimeError, match="did not become healthy"):
        await adapter._ensure_server_started(
            sandbox=sandbox,
            server=server,
            runtime_environment={},
            base_url="http://localhost:43001",
            listen_port=43001,
        )


@pytest.mark.asyncio
async def test_custom_runtime_server_healthcheck_wraps_runtime_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail_healthcheck(*_: object) -> bool:
        raise RuntimeError("connection refused")

    monkeypatch.setattr(custom_runtime_server_module, "_get_ok", fail_healthcheck)
    adapter = CustomRuntimeServerAdapter(
        session_sandbox_manager=FakeSessionSandboxManager(FakeSandbox()),
        runtime_environment_resolver=FakeRuntimeEnvironmentResolver(),
    )
    assert not await adapter._healthcheck(
        base_url="http://localhost:43001",
        server=custom_runtime_server_module._require_custom_server(_prepared()),
    )


def test_custom_runtime_server_requires_custom_server_config() -> None:
    missing_server = replace(_prepared(), custom_server=None)
    with pytest.raises(RuntimeError, match="requires harness.customRuntimeServer"):
        custom_runtime_server_module._require_custom_server(missing_server)


def test_custom_runtime_server_host_url_and_listen_port_validation() -> None:
    server = custom_runtime_server_module._require_custom_server(_prepared())
    assert (
        custom_runtime_server_module._custom_runtime_server_base_url(
            SimpleNamespace(backend_name="e2b"), "sandbox.example"
        )
        == "https://sandbox.example"
    )
    assert (
        custom_runtime_server_module._custom_runtime_server_listen_port(
            SimpleNamespace(backend_name="e2b"), server, "sandbox.example"
        )
        == 8787
    )

    with pytest.raises(RuntimeError, match="does not expose HTTP port hosts"):
        custom_runtime_server_module._custom_runtime_server_host(object(), server)
    with pytest.raises(RuntimeError, match="did not include a port"):
        custom_runtime_server_module._custom_runtime_server_listen_port(
            SimpleNamespace(backend_name="local"), server, "localhost"
        )
    with pytest.raises(RuntimeError, match="was not numeric"):
        custom_runtime_server_module._custom_runtime_server_listen_port(
            SimpleNamespace(backend_name="local"), server, "localhost:not-a-port"
        )


def test_custom_runtime_server_payload_helpers_handle_empty_inputs() -> None:
    payload = build_custom_runtime_advance_payload(
        _prepared(),
        RuntimeAdvanceRequest(
            state=RuntimeAdvanceState(
                session_id="sess_123", message_id="msg_123", attempt=1
            ),
            input_json={"type": "user_message"},
        ),
    )

    assert payload["state_ref"] is None
    tools = payload["tools"]
    assert isinstance(tools, list)
    assert tools[0] == {"kind": "built_in", "name": "read"}
    assert tools[1] == {"kind": "built_in", "name": "bash"}


def test_custom_runtime_server_response_validation_errors() -> None:
    parsed = parse_custom_runtime_advance_response(
        {"text": "hello", "state": {"thread_id": "thread_123"}}
    )
    assert parsed.action_json == {"type": "wait_for_user"}
    assert parsed.state_returned is True
    assert parsed.state_ref is not None
    assert parsed.state_ref.state_json == {"thread_id": "thread_123"}
    assert parsed.events[0].event_type == "assistant.message_completed"
    assert parsed.events[0].data == {"content": [{"type": "text", "text": "hello"}]}

    parsed = parse_custom_runtime_advance_response(
        {"state": {"schema_version": 2, "thread_id": "thread_456"}}
    )
    assert parsed.state_ref is not None
    assert parsed.state_ref.state_json == {
        "schema_version": 2,
        "thread_id": "thread_456",
    }

    parsed = parse_custom_runtime_advance_response({"state": None})
    assert parsed.state_returned is True
    assert parsed.state_ref == RuntimeStateRef()

    parsed = parse_custom_runtime_advance_response(
        {"action": {"type": "wait_for_user"}, "events": None}
    )
    assert parsed.state_returned is False
    assert parsed.events == ()
    assert (
        parse_custom_runtime_advance_response({"events": [{"type": "agent.progress"}]})
        .events[0]
        .data
        == {}
    )
    assert parse_custom_runtime_advance_response(
        {"events": [{"type": "assistant.message_completed", "text": "hello"}]}
    ).events[0].data == {"content": [{"type": "text", "text": "hello"}]}
    assert parse_custom_runtime_advance_response(
        {
            "events": [
                {
                    "type": "assistant.message_completed",
                    "content": [{"type": "text", "text": "hello"}],
                }
            ]
        }
    ).events[0].data == {"content": [{"type": "text", "text": "hello"}]}
    with pytest.raises(RuntimeError, match="events must be a list"):
        parse_custom_runtime_advance_response(
            {"action": {"type": "wait_for_user"}, "events": "bad"}
        )
    with pytest.raises(RuntimeError, match="response.text must be a string"):
        parse_custom_runtime_advance_response({"text": ["bad"]})
    with pytest.raises(RuntimeError, match="response.action must be an object"):
        parse_custom_runtime_advance_response({"action": "bad"})
    with pytest.raises(RuntimeError, match="action.type must be a non-empty string"):
        parse_custom_runtime_advance_response({"action": {"type": ""}})
    with pytest.raises(RuntimeError, match="action.type must be one of"):
        parse_custom_runtime_advance_response({"action": {"type": "sidequest"}})
    for state in [
        "bad",
        {"json": "bad"},
        {"object_key": 7},
        {"bucket": 7},
        {"json": {}, "schema_version": True},
    ]:
        with pytest.raises(RuntimeError):
            parse_custom_runtime_advance_response({"state": state})
    for event in ["bad", {"type": "agent.progress", "data": "bad"}, {"data": {}}]:
        with pytest.raises(RuntimeError):
            parse_custom_runtime_advance_response({"events": [event]})


def test_custom_runtime_server_http_helpers(monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeResponse:
        status = 204

        def __enter__(self):
            return self

        def __exit__(self, *_: object) -> None:
            return None

        def read(self) -> bytes:
            return b'{"ok":true}'

    requests: list[object] = []

    def fake_urlopen(req: object, timeout: int) -> FakeResponse:
        requests.append((req, timeout))
        return FakeResponse()

    monkeypatch.setattr(
        custom_runtime_server_module.urllib_request, "urlopen", fake_urlopen
    )
    assert custom_runtime_server_module._get_ok("http://server", "/health", 5)
    assert custom_runtime_server_module._post_json(
        "http://server", "/advance", {"hello": "world"}, 30
    ) == {"ok": True}
    assert len(requests) == 2

    def url_error(*_: object, **__: object) -> object:
        raise custom_runtime_server_module.urllib_error.URLError("offline")

    monkeypatch.setattr(
        custom_runtime_server_module.urllib_request, "urlopen", url_error
    )
    with pytest.raises(RuntimeError, match="healthcheck failed"):
        custom_runtime_server_module._get_ok("http://server", "/health", 5)
    with pytest.raises(RuntimeError, match="request failed"):
        custom_runtime_server_module._post_json("http://server", "/advance", {}, 30)

    def http_error(*_: object, **__: object) -> object:
        raise custom_runtime_server_module.urllib_error.HTTPError(
            url="http://server/advance",
            code=500,
            msg="server error",
            hdrs=HTTPMessage(),
            fp=io.BytesIO(b"boom"),
        )

    monkeypatch.setattr(
        custom_runtime_server_module.urllib_request, "urlopen", http_error
    )
    with pytest.raises(RuntimeError, match="HTTP 500: boom"):
        custom_runtime_server_module._post_json("http://server", "/advance", {}, 30)

    class ListResponse(FakeResponse):
        def read(self) -> bytes:
            return b"[]"

    monkeypatch.setattr(
        custom_runtime_server_module.urllib_request,
        "urlopen",
        lambda *_, **__: ListResponse(),
    )
    with pytest.raises(RuntimeError, match="response must be an object"):
        custom_runtime_server_module._post_json("http://server", "/advance", {}, 30)


class FakePiExecutor:
    def __init__(self, result: RuntimeAdvanceResult) -> None:
        self.result = result
        self.requests: list[RuntimeAdvanceRequest] = []

    async def advance(
        self,
        *,
        prepared: PreparedSessionExecution,
        request: RuntimeAdvanceRequest,
    ) -> RuntimeAdvanceResult:
        assert prepared is not None
        self.requests.append(request)
        return self.result


@pytest.mark.asyncio
async def test_pi_runtime_adapter_translates_compact_input() -> None:
    state = RuntimeAdvanceState(session_id="sess_123", message_id="msg_123", attempt=1)
    executor = FakePiExecutor(
        RuntimeAdvanceResult(
            state=state,
            events=(),
            next_action_json={"type": "wait_for_user"},
        )
    )

    await PiRuntimeAdapter(executor).advance(
        prepared=_prepared(),
        request=RuntimeAdvanceRequest(state=state, input_json={"type": "compact"}),
    )

    assert executor.requests[0].input_json["type"] == "manual_compact"


@pytest.mark.asyncio
async def test_pi_runtime_adapter_translates_inputs_and_actions() -> None:
    state = RuntimeAdvanceState(session_id="sess_123", message_id="msg_123", attempt=1)
    executor = FakePiExecutor(
        RuntimeAdvanceResult(
            state=state,
            events=(SessionTurnEvent(event_type="pi.progress", data={}),),
            next_action_json={"type": "call_tool", "callId": "call_1", "tool": "read"},
        )
    )
    adapter = PiRuntimeAdapter(executor)

    result = await adapter.advance(
        prepared=_prepared(),
        request=RuntimeAdvanceRequest(
            state=state,
            input_json={"type": "tool_result", "call_id": "call_1", "is_error": False},
        ),
    )

    assert executor.requests[0].input_json == {
        "type": "tool_result",
        "callId": "call_1",
        "isError": False,
    }
    assert result.next_action_json == {
        "type": "call_tool",
        "callId": "call_1",
        "tool": "read",
        "call_id": "call_1",
        "tool_call_id": "call_1",
    }
    assert result.events[0].event_type == "pi.progress"


@pytest.mark.asyncio
async def test_pi_runtime_adapter_translates_llm_results_and_actions() -> None:
    state = RuntimeAdvanceState(session_id="sess_123", message_id="msg_123", attempt=1)
    executor = FakePiExecutor(
        RuntimeAdvanceResult(
            state=state,
            events=(),
            next_action_json={"type": "call_llm", "callId": "llm_1"},
        )
    )
    adapter = PiRuntimeAdapter(executor)

    result = await adapter.advance(
        prepared=_prepared(),
        request=RuntimeAdvanceRequest(
            state=state,
            input_json={"type": "llm_result", "call_id": "llm_1"},
        ),
    )

    assert executor.requests[0].input_json == {
        "type": "llm_result",
        "callId": "llm_1",
    }
    assert result.next_action_json == {
        "type": "call_llm",
        "callId": "llm_1",
        "call_id": "llm_1",
    }


@pytest.mark.asyncio
async def test_pi_runtime_adapter_leaves_unknown_shapes_unchanged() -> None:
    state = RuntimeAdvanceState(session_id="sess_123", message_id="msg_123", attempt=1)
    action = {"type": "wait_for_user"}
    input_json = {"type": "user_message"}
    executor = FakePiExecutor(
        RuntimeAdvanceResult(state=state, events=(), next_action_json=action)
    )
    adapter = PiRuntimeAdapter(executor)

    result = await adapter.advance(
        prepared=_prepared(),
        request=RuntimeAdvanceRequest(state=state, input_json=input_json),
    )

    assert executor.requests[0].input_json is input_json
    assert result.next_action_json is action
