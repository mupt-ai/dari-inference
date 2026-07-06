from __future__ import annotations

from typing import get_type_hints

from agent_host.contracts import RuntimeAdvanceResult, RuntimeAdvanceState
from agent_host.contracts.temporal import (
    RuntimeStateRef,
    PreparedSessionExecution,
    _runtime_turn_llm_config,
    _runtime_turn_llm_retry_policy,
    _runtime_turn_metadata,
)


def test_prepared_session_execution_snapshot_ref_type_hint_resolves() -> None:
    assert get_type_hints(PreparedSessionExecution)["state_ref"] == (
        RuntimeStateRef | None
    )


def test_runtime_advance_result_with_state_ref_replaces_nested_state() -> None:
    state = RuntimeAdvanceState(session_id="sess_123", message_id="msg_123", attempt=1)
    state_ref = RuntimeStateRef(object_key="runtime/sess_123.json")

    result = RuntimeAdvanceResult(
        state=state,
        events=(),
        next_action_json={"type": "wait_for_user"},
    ).with_state_ref(state_ref)

    assert result.state.state_ref == state_ref


def test_runtime_turn_prepared_turn_prunes_host_only_runtime_metadata() -> None:
    prepared = PreparedSessionExecution(
        session_id="sess_123",
        message_id="msg_1",
        attempt=1,
        version_id="ver_123",
        harness_kind="pi",
        harness_protocol="dari-runtime-v1",
        message_parts=[{"type": "text", "text": "hello"}],
        llm_config_json={
            "model": "deepseek-ai/DeepSeek-V4-Pro",
            "base_url": "https://inference.fireworks.co/v1",
            "api_key_secret": "FIREWORKS_API_KEY",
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

    runtime_turn_prepared = prepared.as_runtime_turn_prepared()

    assert runtime_turn_prepared.llm_config_json == {
        "model": "deepseek-ai/DeepSeek-V4-Pro",
        "base_url": "https://inference.fireworks.co/v1",
    }
    assert runtime_turn_prepared.llm_retry_policy_json == {
        "maximum_attempts": 5,
        "initial_interval_seconds": 2,
        "backoff_coefficient": 1.5,
        "maximum_interval_seconds": 20,
    }
    assert runtime_turn_prepared.version_runtime_metadata_json == {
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
        harness_kind="pi",
        harness_protocol="dari-runtime-v1",
        message_parts=[],
        version_runtime_metadata_json=None,
    )

    assert prepared.with_session_sandbox_id("sbx_123").session_sandbox_id == "sbx_123"
    assert _runtime_turn_llm_config(None) is None
    assert _runtime_turn_llm_retry_policy({"retry_policy": "fast"}) is None
    assert _runtime_turn_metadata(None) is None
    assert _runtime_turn_metadata({"agent_host": "metadata"}) is None
    assert _runtime_turn_metadata({"agent_host": {"other": True}}) is None
