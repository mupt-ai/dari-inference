from __future__ import annotations

from typing import get_type_hints

from agent_host.contracts.temporal import (
    PiWorkflowSnapshotRef,
    PreparedSessionExecution,
)


def test_prepared_session_execution_snapshot_ref_type_hint_resolves() -> None:
    assert get_type_hints(PreparedSessionExecution)["snapshot_ref"] == (
        PiWorkflowSnapshotRef | None
    )


def test_pi_loop_prepared_turn_prunes_host_only_runtime_metadata() -> None:
    prepared = PreparedSessionExecution(
        session_id="sess_123",
        message_id="msg_1",
        attempt=1,
        version_id="ver_123",
        message_parts=[{"type": "text", "text": "hello"}],
        llm_config_json={
            "model": "anthropic/claude-sonnet-4.6",
            "base_url": "https://openrouter.ai/api/v1",
            "api_key_secret": "OPENROUTER_API_KEY",
        },
        version_runtime_metadata_json={
            "agent_host": {
                "execution_backend": "worker",
                "managed_resources": {
                    "system_prompt": "hello",
                    "tool_profile": {"builtin_tools": ["bash"]},
                },
                "manifest_sandbox_prepared_runtime": {
                    "provider": "e2b",
                    "template_id": "tmpl_123",
                },
            }
        },
    )

    pi_loop_prepared = prepared.as_pi_loop_prepared_turn()

    assert pi_loop_prepared.llm_config_json == {
        "model": "anthropic/claude-sonnet-4.6",
        "base_url": "https://openrouter.ai/api/v1",
    }
    assert pi_loop_prepared.version_runtime_metadata_json == {
        "agent_host": {
            "execution_backend": "worker",
            "managed_resources": {
                "system_prompt": "hello",
                "tool_profile": {"builtin_tools": ["bash"]},
            },
        }
    }
