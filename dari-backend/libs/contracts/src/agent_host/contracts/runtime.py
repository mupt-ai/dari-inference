"""Dari Runtime Protocol contracts."""

from dataclasses import dataclass, replace
from typing import Literal, Self


@dataclass(frozen=True, slots=True)
class RuntimeStateRef:
    """Durable ref for one persisted runtime state checkpoint."""

    object_key: str | None = None
    bucket: str | None = None
    schema_version: int = 1
    state_json: dict | None = None


@dataclass(frozen=True, slots=True)
class RuntimeCustomServerConfig:
    """Sandbox-local runtime HTTP server endpoint kept for stored metadata compatibility."""

    command: str
    port: int
    health_path: str
    advance_path: str


@dataclass(frozen=True, slots=True)
class RuntimeHostCustomTool:
    """One host-executed custom tool prepared for runtime bootstrap and execution."""

    name: str
    description: str
    input_schema_json: dict
    runtime: str
    handler: str
    retries: int | None = None
    retry_policy_json: dict | None = None
    timeout_seconds: int | None = None


@dataclass(frozen=True, slots=True)
class RuntimeExternalCustomTool:
    """One caller/webhook-executed custom tool exposed to the runtime."""

    name: str
    description: str
    input_schema_json: dict
    output_schema_json: dict | None = None
    timeout_seconds: int | None = None


@dataclass(frozen=True, slots=True)
class RuntimeManagedSkill:
    """One managed skill registration passed into runtime bootstrap."""

    name: str
    description: str
    location: str
    base_dir: str
    content: str
    disable_model_invocation: bool = False


@dataclass(frozen=True, slots=True)
class RuntimeTurnPrepared:
    """Minimal payload required to advance one runtime turn."""

    session_id: str
    message_id: str
    attempt: int
    harness_kind: str
    harness_protocol: str
    message_parts: list[dict]
    version_runtime_metadata_json: dict | None
    custom_server: RuntimeCustomServerConfig | None = None
    built_in_tool_names: tuple[str, ...] = ()
    state_ref: RuntimeStateRef | None = None
    llm_config_json: dict | None = None
    llm_retry_policy_json: dict | None = None
    managed_skills: tuple[RuntimeManagedSkill, ...] = ()
    host_custom_tools: tuple[RuntimeHostCustomTool, ...] = ()
    external_custom_tools: tuple[RuntimeExternalCustomTool, ...] = ()


@dataclass(frozen=True, slots=True)
class RuntimeToolCallRequest:
    """One external runtime tool execution request prepared by a runtime."""

    tool_call_id: str
    tool_name: str
    raw_arguments: dict | list | str | int | float | bool | None
    args: dict | list | str | int | float | bool | None


@dataclass(frozen=True, slots=True)
class RuntimeToolExecutionContext:
    """Minimal sandbox acquisition context for one runtime tool execution."""

    session_id: str
    message_id: str
    attempt: int
    version_id: str
    session_sandbox_id: str | None = None
    organization_id: str | None = None
    created_by_user_id: str | None = None


@dataclass(frozen=True, slots=True)
class RuntimePreparedProviderRequest:
    """One external LLM provider request prepared for host-side execution."""

    model_json: dict
    context_json: dict
    options_json: dict


@dataclass(frozen=True, slots=True)
class RuntimePreparedCompactionRequest:
    """One external context-compaction request prepared for host-side execution."""

    model_json: dict
    context_json: dict
    options_json: dict


@dataclass(frozen=True, slots=True)
class RuntimeLlmCallRequest:
    """Unified provider-call request used across the runtime boundary."""

    kind: Literal["provider", "compaction"]
    model_json: dict | None = None
    context_json: dict | None = None
    options_json: dict | None = None
    request_ref: RuntimeStateRef | None = None


@dataclass(frozen=True, slots=True)
class RuntimeLlmCost:
    """Safe provider cost metadata returned by external provider execution."""

    provider: Literal["baseten", "openai", "anthropic"]
    model: str
    input_tokens: int
    cached_input_tokens: int
    reasoning_tokens: int
    output_tokens: int
    total_cost_usd: str
    started_at: str
    ended_at: str
    provider_request_id: str | None = None
    input_cost_usd: str | None = None
    cached_input_cost_usd: str | None = None
    reasoning_cost_usd: str | None = None
    output_cost_usd: str | None = None
    metadata_json: dict | None = None
    managed: bool = True


@dataclass(frozen=True, slots=True)
class RuntimeLlmCallResult:
    """Unified result returned by host-side provider execution."""

    kind: Literal["assistant_message", "raw_result"]
    message_json: dict | None = None
    result_json: dict | list | str | int | float | bool | None = None
    cost_json: RuntimeLlmCost | None = None
    context_overflow: bool = False


@dataclass(frozen=True, slots=True)
class RuntimeCompletedToolCall:
    """Completed external tool execution result."""

    tool_call_id: str
    result: dict | list | str | int | float | bool | None
    is_error: bool


@dataclass(frozen=True, slots=True)
class SessionTurnEvent:
    """Normalized event emitted during one managed turn attempt."""

    event_type: str
    data: dict


@dataclass(frozen=True, slots=True)
class SessionTurnResult:
    """Normalized result for one session workflow turn attempt."""

    status: str
    output: dict | None = None
    events: tuple[SessionTurnEvent, ...] = ()
    rollback_state_ref: RuntimeStateRef | None = None


@dataclass(frozen=True, slots=True)
class RuntimeAdvanceState:
    """Minimal worker-owned handle for one in-flight runtime turn."""

    session_id: str
    message_id: str
    attempt: int
    state_ref: RuntimeStateRef | None = None


@dataclass(frozen=True, slots=True)
class RuntimeAdvanceRequest:
    """One runtime advance request."""

    state: RuntimeAdvanceState
    input_json: dict


@dataclass(frozen=True, slots=True)
class RuntimeAdvanceResult:
    """Result of advancing a runtime to the next boundary."""

    state: RuntimeAdvanceState
    events: tuple[SessionTurnEvent, ...]
    next_action_json: dict

    def with_state_ref(self, state_ref: RuntimeStateRef | None) -> Self:
        """Return a copy with the advance state pinned to ``state_ref``."""
        return replace(self, state=replace(self.state, state_ref=state_ref))


__all__ = [
    "RuntimeAdvanceRequest",
    "RuntimeAdvanceResult",
    "RuntimeAdvanceState",
    "RuntimeCompletedToolCall",
    "RuntimeCustomServerConfig",
    "RuntimeExternalCustomTool",
    "RuntimeLlmCallRequest",
    "RuntimeLlmCallResult",
    "RuntimeLlmCost",
    "RuntimeHostCustomTool",
    "RuntimeManagedSkill",
    "RuntimePreparedCompactionRequest",
    "RuntimePreparedProviderRequest",
    "RuntimeStateRef",
    "RuntimeToolCallRequest",
    "RuntimeToolExecutionContext",
    "RuntimeTurnPrepared",
    "SessionTurnEvent",
    "SessionTurnResult",
]
