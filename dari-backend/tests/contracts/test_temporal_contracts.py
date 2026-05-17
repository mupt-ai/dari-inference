from __future__ import annotations

from typing import get_type_hints

from agent_host.contracts.temporal import (
    PiWorkflowSnapshotRef,
    PreparedSessionExecution,
    _pi_turn_llm_config,
    _pi_turn_llm_retry_policy,
    _pi_turn_runtime_metadata,
)


def test_prepared_session_execution_snapshot_ref_type_hint_resolves() -> None:
    assert get_type_hints(PreparedSessionExecution)["snapshot_ref"] == (
        PiWorkflowSnapshotRef | None
    )


def test_pi_turn_prepared_turn_prunes_host_only_runtime_metadata() -> None:
    prepared = PreparedSessionExecution(
        session_id="sess_123",
        message_id="msg_1",
        attempt=1,
        version_id="ver_123",
        message_parts=[{"type": "text", "text": "hello"}],
        llm_config_json={
            "model": "openai/gpt-5.5",
            "base_url": "https://openrouter.ai/api/v1",
            "api_key_secret": "OPENROUTER_API_KEY",
            "retry_policy": {
                "maximum_attempts": 5,
                "initial_interval_seconds": 2,
                "backoff_coefficient": 1.5,
                "maximum_interval_seconds": 20,
            },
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

    pi_turn_prepared = prepared.as_pi_turn_prepared()

    assert pi_turn_prepared.llm_config_json == {
        "model": "openai/gpt-5.5",
        "base_url": "https://openrouter.ai/api/v1",
    }
    assert pi_turn_prepared.llm_retry_policy_json == {
        "maximum_attempts": 5,
        "initial_interval_seconds": 2,
        "backoff_coefficient": 1.5,
        "maximum_interval_seconds": 20,
    }
    assert pi_turn_prepared.version_runtime_metadata_json == {
        "agent_host": {
            "execution_backend": "worker",
            "managed_resources": {
                "system_prompt": "hello",
                "tool_profile": {"builtin_tools": ["bash"]},
            },
        }
    }


def test_prepared_session_execution_edge_helpers() -> None:
    prepared = PreparedSessionExecution(
        session_id="sess_123",
        message_id="msg_1",
        attempt=1,
        version_id="ver_123",
        message_parts=[],
        version_runtime_metadata_json=None,
    )

    assert prepared.with_session_sandbox_id("sbx_123").session_sandbox_id == "sbx_123"
    assert _pi_turn_llm_config(None) is None
    assert _pi_turn_llm_retry_policy({"retry_policy": "fast"}) is None
    assert _pi_turn_runtime_metadata(None) is None
    assert _pi_turn_runtime_metadata({"agent_host": "metadata"}) is None
    assert _pi_turn_runtime_metadata({"agent_host": {"other": True}}) is None
