from __future__ import annotations

from pathlib import Path

import pytest

from agent_host.contracts import (
    PiSessionExecutionState,
    PreparedSessionExecution,
    SessionTurnEvent,
    SessionTurnResult,
)
from agent_host.execution import (
    InMemoryObjectStore,
    PiSessionRunner,
    build_source_snapshot_archive,
)


class FakeRuntimeEnvironmentResolver:
    async def build_for_session(self, session_id: str) -> dict[str, str]:
        return {"ANTHROPIC_API_KEY": f"key-for-{session_id}"}


class FakePiSessionRunner(PiSessionRunner):
    def __init__(self, *, responses: list[dict[str, object]], **kwargs) -> None:
        super().__init__(**kwargs)
        self.responses = responses
        self.calls: list[tuple[dict[str, object], dict[str, str]]] = []

    async def _invoke_runner(  # type: ignore[override]
        self,
        payload: dict[str, object],
        *,
        runtime_environment: dict[str, str],
    ) -> dict[str, object]:
        self.calls.append((payload, runtime_environment))
        if not self.responses:
            raise AssertionError("No fake Pi runner response was configured.")
        return self.responses.pop(0)


def _build_prepared() -> PreparedSessionExecution:
    return PreparedSessionExecution(
        session_id="sess_123",
        message_id="msg_123",
        attempt=1,
        version_id="ver_123",
        manifest_json={"sdk": "pi", "entrypoint": "src/agent.ts:agent"},
        source_bundle_key="bundles/source.tar.gz",
        message_parts=[{"type": "text", "text": "Hello from Dari"}],
        message_metadata={"ticket_id": "T-1042"},
        runtime_metadata_json=None,
    )


def _build_state(next_command_json: dict[str, object]) -> PiSessionExecutionState:
    return PiSessionExecutionState(
        session_id="sess_123",
        message_id="msg_123",
        attempt=1,
        workspace_path="/tmp/workspace",
        agent_dir_path="/tmp/workspace/.dari/pi-agent-host",
        runtime_environment={"ANTHROPIC_API_KEY": "key-for-sess_123"},
        loop_state_json={"phase": "awaiting_assistant", "terminalStatus": "running"},
        next_command_json=next_command_json,
    )


@pytest.mark.asyncio
async def test_pi_session_runner_initializes_workspace_and_loop_state(
    tmp_path: Path,
) -> None:
    deploy_root = tmp_path / "repo"
    deploy_root.mkdir()
    (deploy_root / "dari.yml").write_text("name: support-agent\n", encoding="utf-8")
    (deploy_root / "README.md").write_text("hello\n", encoding="utf-8")
    archive = build_source_snapshot_archive(deploy_root, tmp_path / "snapshot.tar.gz")
    object_store = InMemoryObjectStore()
    await object_store.write_object(
        bucket="snapshots-test",
        object_key="bundles/source.tar.gz",
        content_type="application/gzip",
        payload=archive.archive_path.read_bytes(),
    )

    runner = FakePiSessionRunner(
        responses=[
            {
                "ok": True,
                "state": {
                    "phase": "preparing_prompt",
                    "terminalStatus": "running",
                },
            }
        ],
        runtime_root=tmp_path / "runtime",
        workspace_root=tmp_path / "workspaces",
        node_executable="node",
        object_store=object_store,
        source_snapshot_bucket="snapshots-test",
        runtime_environment_resolver=FakeRuntimeEnvironmentResolver(),
        runner_timeout_seconds=30,
    )

    state = await runner.initialize_execution(_build_prepared())

    workspace_path = Path(state.workspace_path)
    assert (workspace_path / "dari.yml").read_text(encoding="utf-8") == (
        "name: support-agent\n"
    )
    assert (
        workspace_path / ".dari" / "pi-agent-host" / "source-bundle-key.txt"
    ).read_text(encoding="utf-8") == "bundles/source.tar.gz"
    assert state.runtime_environment == {"ANTHROPIC_API_KEY": "key-for-sess_123"}
    assert state.next_command_json == {"type": "prepare_prompt"}
    assert state.loop_state_json == {
        "phase": "preparing_prompt",
        "terminalStatus": "running",
    }
    assert runner.calls == [
        (
            {
                "command": "initialize_session_loop",
                "cwd": str(workspace_path),
                "agentDir": str(workspace_path / ".dari" / "pi-agent-host"),
                "prompt": "Hello from Dari",
            },
            {"ANTHROPIC_API_KEY": "key-for-sess_123"},
        )
    ]


@pytest.mark.asyncio
async def test_pi_session_runner_handles_tool_boundary_and_terminal_result(
    tmp_path: Path,
) -> None:
    runner = FakePiSessionRunner(
        responses=[
            {
                "ok": True,
                "result": {
                    "state": {
                        "phase": "awaiting_tool_execution",
                        "terminalStatus": "running",
                    },
                    "nextAction": "complete_tool_call",
                    "toolExecutionRequests": [
                        {
                            "toolCallId": "tool_1",
                            "toolName": "read",
                            "rawArguments": {"filePath": "README.md"},
                            "args": {"filePath": "README.md"},
                        }
                    ],
                },
            },
            {
                "ok": True,
                "result": {
                    "content": [{"type": "text", "text": "README contents"}],
                    "details": None,
                },
                "isError": False,
            },
            {
                "ok": True,
                "result": {
                    "state": {
                        "phase": "completed",
                        "terminalStatus": "completed",
                    },
                    "nextAction": "completed",
                    "terminalMessages": [
                        {
                            "role": "assistant",
                            "content": [{"type": "text", "text": "All done"}],
                        }
                    ],
                },
            },
        ],
        runtime_root=tmp_path / "runtime",
        workspace_root=tmp_path / "workspaces",
        node_executable="node",
        object_store=InMemoryObjectStore(),
        source_snapshot_bucket="snapshots-test",
        runtime_environment_resolver=FakeRuntimeEnvironmentResolver(),
        runner_timeout_seconds=30,
    )

    state = await runner.run_step(_build_state({"type": "prepare_tool_calls"}))

    assert state.pending_tool_requests[0].tool_name == "read"
    assert state.next_command_json == {"type": "complete_tool_call"}

    state = await runner.execute_tool_call(state)

    assert state.next_command_json == {
        "type": "complete_tool_call",
        "toolCallId": "tool_1",
        "result": {
            "content": [{"type": "text", "text": "README contents"}],
            "details": None,
        },
        "isError": False,
    }

    state = await runner.run_step(state)

    assert state.terminal_result == SessionTurnResult(
        status="completed",
        output={"parts": [{"type": "text", "text": "All done"}]},
        events=(
            SessionTurnEvent(
                event_type="message.output.delta",
                data={"type": "text_delta", "text": "All done"},
            ),
        ),
    )
