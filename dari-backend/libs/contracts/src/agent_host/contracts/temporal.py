"""Temporal workflow contracts."""

from dataclasses import dataclass, replace
from typing import Literal


@dataclass(frozen=True, slots=True)
class SessionWorkflowInput:
    """Startup payload for one durable session workflow."""

    session_id: str
    idle_timeout_seconds: int | None = None
    continue_as_new_after_messages: int | None = None
    activity_task_queue: str | None = None


@dataclass(frozen=True, slots=True)
class StarterAgentPublishWorkflowInput:
    """Startup payload for one dashboard starter-agent publish workflow."""

    agent_id: str
    organization_id: str
    user_id: str
    activity_task_queue: str | None = None


@dataclass(frozen=True, slots=True)
class PiWorkflowSnapshotRef:
    """Durable ref for one persisted Pi workflow snapshot bundle."""

    object_key: str
    bucket: str | None = None
    schema_version: int = 1


@dataclass(frozen=True, slots=True)
class PiManagedCustomTool:
    """One managed main custom tool prepared for Pi bootstrap and execution."""

    name: str
    description: str
    input_schema_json: dict
    runtime: str
    handler: str
    retries: int | None = None
    retry_policy_json: dict | None = None
    timeout_seconds: int | None = None


@dataclass(frozen=True, slots=True)
class PiExternalCustomTool:
    """One caller-executed custom tool exposed to Pi."""

    name: str
    description: str
    input_schema_json: dict
    output_schema_json: dict | None = None
    timeout_seconds: int | None = None


@dataclass(frozen=True, slots=True)
class ExternalToolResultSignal:
    """Validated external tool result submitted by the API caller."""

    session_id: str
    message_id: str
    tool_call_id: str
    result: dict | list | str | int | float | bool | None
    is_error: bool


@dataclass(frozen=True, slots=True)
class PiManagedSkill:
    """One managed skill registration passed into the Pi bootstrap."""

    name: str
    description: str
    location: str
    base_dir: str
    content: str
    disable_model_invocation: bool = False


@dataclass(frozen=True, slots=True)
class PiTurnPrepared:
    """Minimal payload required to bootstrap a Pi turn."""

    session_id: str
    message_id: str
    attempt: int
    message_parts: list[dict]
    version_runtime_metadata_json: dict | None
    snapshot_ref: PiWorkflowSnapshotRef | None = None
    llm_config_json: dict | None = None
    llm_retry_policy_json: dict | None = None
    managed_skills: tuple[PiManagedSkill, ...] = ()
    managed_custom_tools: tuple[PiManagedCustomTool, ...] = ()
    external_custom_tools: tuple[PiExternalCustomTool, ...] = ()


@dataclass(frozen=True, slots=True)
class SessionWorkflowWakeSignal:
    """Signal payload used to wake an existing session workflow."""

    trigger: str


@dataclass(frozen=True, slots=True)
class SessionWorkflowState:
    """Queryable session workflow state for tests and observability."""

    session_id: str | None
    wake_count: int
    shutdown_requested: bool
    current_message_id: str | None = None
    processed_message_count: int = 0


@dataclass(frozen=True, slots=True)
class ClaimedQueuedMessage:
    """Minimal claimed-message ref carried inside the workflow."""

    session_id: str
    message_id: str


@dataclass(frozen=True, slots=True)
class PreparedSessionExecution:
    """Workflow-local session execution refs prepared for one claimed message.

    This is the worker's immutable turn bootstrap bundle. Downstream activities
    may use this full payload directly or derive narrower requests from it.
    """

    session_id: str
    message_id: str
    attempt: int
    version_id: str
    message_parts: list[dict]
    # Agent Host-managed runtime config copied from the pinned version.
    # This is used to construct or reconstruct the runtime environment and is not
    # Pi session state.
    version_runtime_metadata_json: dict | None
    session_sandbox_id: str | None = None
    snapshot_ref: PiWorkflowSnapshotRef | None = None
    # Narrow LLM config extracted from the manifest for Pi steppable RPC bootstrap.
    llm_config_json: dict | None = None
    managed_skills: tuple[PiManagedSkill, ...] = ()
    managed_custom_tools: tuple[PiManagedCustomTool, ...] = ()
    external_custom_tools: tuple[PiExternalCustomTool, ...] = ()
    organization_id: str | None = None
    created_by_user_id: str | None = None

    def as_pi_turn_prepared(self) -> PiTurnPrepared:
        """Return only the fields required to bootstrap a Pi turn."""
        return PiTurnPrepared(
            session_id=self.session_id,
            message_id=self.message_id,
            attempt=self.attempt,
            message_parts=self.message_parts,
            version_runtime_metadata_json=_pi_turn_runtime_metadata(
                self.version_runtime_metadata_json
            ),
            snapshot_ref=self.snapshot_ref,
            llm_config_json=_pi_turn_llm_config(self.llm_config_json),
            llm_retry_policy_json=_pi_turn_llm_retry_policy(self.llm_config_json),
            managed_skills=self.managed_skills,
            managed_custom_tools=self.managed_custom_tools,
            external_custom_tools=self.external_custom_tools,
        )

    def as_tool_execution_context(self) -> "PiToolExecutionContext":
        """Return only the fields required to acquire and use a session sandbox."""
        return PiToolExecutionContext(
            session_id=self.session_id,
            message_id=self.message_id,
            attempt=self.attempt,
            version_id=self.version_id,
            session_sandbox_id=self.session_sandbox_id,
            organization_id=self.organization_id,
            created_by_user_id=self.created_by_user_id,
        )

    def with_session_sandbox_id(
        self, session_sandbox_id: str
    ) -> "PreparedSessionExecution":
        """Return a copy pinned to one provisioned session sandbox."""
        return replace(self, session_sandbox_id=session_sandbox_id)


def _pi_turn_llm_config(llm_config: dict | None) -> dict | None:
    """Drop host-only LLM credential references before handing a turn to Pi."""
    if not isinstance(llm_config, dict):
        return None
    return {
        key: llm_config[key]
        for key in ("provider", "model", "base_url")
        if key in llm_config
    }


def _pi_turn_llm_retry_policy(llm_config: dict | None) -> dict | None:
    """Return host-only LLM retry settings for Temporal provider activities."""
    if not isinstance(llm_config, dict):
        return None
    retry_policy = llm_config.get("retry_policy")
    if not isinstance(retry_policy, dict):
        return None
    return dict(retry_policy)


def _pi_turn_runtime_metadata(runtime_metadata: dict | None) -> dict | None:
    """Drop host-only runtime metadata before handing a turn to the Pi loop."""
    if not isinstance(runtime_metadata, dict):
        return None
    agent_host = runtime_metadata.get("agent_host")
    if not isinstance(agent_host, dict):
        return None

    compact_agent_host: dict[str, object] = {}
    if "execution_backend" in agent_host:
        compact_agent_host["execution_backend"] = agent_host["execution_backend"]
    managed_resources = agent_host.get("managed_resources")
    if isinstance(managed_resources, dict):
        compact_agent_host["managed_resources"] = managed_resources

    if not compact_agent_host:
        return None
    return {"agent_host": compact_agent_host}


@dataclass(frozen=True, slots=True)
class SessionTurnEvent:
    """Normalized event emitted during one managed turn attempt.

    These events are boundary outputs. They are persisted into the platform event
    model and are intentionally separate from the Temporal resume state.
    """

    event_type: str
    data: dict


@dataclass(frozen=True, slots=True)
class SessionTurnResult:
    """Normalized result for one session workflow turn attempt.

    This is the worker-facing terminal result for one message attempt after Pi has
    finished. It is not part of Pi's own internal session file format.
    """

    status: str
    output: dict | None = None
    events: tuple[SessionTurnEvent, ...] = ()
    rollback_snapshot_ref: PiWorkflowSnapshotRef | None = None


@dataclass(frozen=True, slots=True)
class PiToolExecutionRequest:
    """One external Pi tool execution request prepared by the Node runtime.

    These requests are extracted from one Pi step result and carried by Temporal
    only until the corresponding tool calls have been executed.
    """

    tool_call_id: str
    tool_name: str
    # Original arguments as emitted by Pi before any worker-side normalization.
    raw_arguments: dict | list | str | int | float | bool | None
    # Arguments the worker should pass back into the tool execution boundary.
    args: dict | list | str | int | float | bool | None


@dataclass(frozen=True, slots=True)
class PiToolExecutionContext:
    """Minimal sandbox acquisition context for one Pi tool execution."""

    session_id: str
    message_id: str
    attempt: int
    version_id: str
    session_sandbox_id: str | None = None
    organization_id: str | None = None
    created_by_user_id: str | None = None


@dataclass(frozen=True, slots=True)
class PiPreparedProviderRequest:
    """One external Pi provider request prepared for host-side execution."""

    # Serialized Pi model descriptor.
    model_json: dict
    # Serialized Pi context payload containing system prompt, transcript, and tools.
    context_json: dict
    # Serialized Pi stream options with auth/signal stripped.
    options_json: dict


@dataclass(frozen=True, slots=True)
class PiPreparedCompactionRequest:
    """One external Pi compaction request prepared for host-side execution."""

    model_json: dict
    context_json: dict
    options_json: dict


@dataclass(frozen=True, slots=True)
class PiProviderCallRequest:
    """Unified provider-call request used by Pi steppable RPC."""

    kind: Literal["provider", "compaction"]
    model_json: dict | None = None
    context_json: dict | None = None
    options_json: dict | None = None
    request_ref: PiWorkflowSnapshotRef | None = None


@dataclass(frozen=True, slots=True)
class PiProviderCost:
    """Safe provider cost metadata returned by external provider execution."""

    provider: Literal["openrouter", "openai", "anthropic"]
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
class PiProviderCallResult:
    """Unified result returned by host-side provider execution."""

    kind: Literal["assistant_message", "raw_result"]
    message_json: dict | None = None
    result_json: dict | list | str | int | float | bool | None = None
    cost_json: PiProviderCost | None = None
    context_overflow: bool = False


@dataclass(frozen=True, slots=True)
class PiCompletedToolCall:
    """Completed external tool execution result."""

    tool_call_id: str
    result: dict | list | str | int | float | bool | None
    is_error: bool


@dataclass(frozen=True, slots=True)
class PiSteppableState:
    """Minimal Temporal-owned handle for one in-flight steppable Pi turn."""

    session_id: str
    message_id: str
    attempt: int
    snapshot_ref: PiWorkflowSnapshotRef | None = None


@dataclass(frozen=True, slots=True)
class PiSteppableAdvanceRequest:
    """One upstream steppable Pi advance request."""

    state: PiSteppableState
    input_json: dict


@dataclass(frozen=True, slots=True)
class PiSteppableAdvanceResult:
    """Result of advancing upstream steppable Pi to the next boundary."""

    state: PiSteppableState
    events: tuple[SessionTurnEvent, ...]
    next_action_json: dict
