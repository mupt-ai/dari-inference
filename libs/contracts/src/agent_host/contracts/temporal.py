"""Temporal workflow contracts."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class SessionWorkflowInput:
    """Startup payload for one durable session workflow."""

    session_id: str
    idle_timeout_seconds: int | None = None
    pi_kernel_task_queue: str | None = None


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
class PiWorkflowSnapshotRef:
    """Durable ref for one persisted PI workflow snapshot bundle."""

    object_key: str
    bucket: str | None = None
    schema_version: int = 1


@dataclass(frozen=True, slots=True)
class PreparedSessionExecution:
    """Version-pinned execution refs prepared for one claimed message.

    This is the worker's immutable input for starting one turn attempt. It includes
    the published version metadata needed to build or rebuild the runtime, but it
    does not include PI's durable session transcript file.
    """

    session_id: str
    message_id: str
    attempt: int
    version_id: str
    manifest_json: dict
    message_parts: list[dict]
    # Agent Host-managed runtime config copied from the pinned version.
    # This is used to construct or reconstruct the runtime environment and is not
    # PI session state.
    version_runtime_metadata_json: dict | None
    execution_backend_id: str | None
    session_sandbox_id: str | None = None
    snapshot_ref: PiWorkflowSnapshotRef | None = None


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

    This is the worker-facing terminal result for one message attempt after PI has
    finished. It is not part of PI's own internal session file format.
    """

    status: str
    output: dict | None = None
    events: tuple[SessionTurnEvent, ...] = ()


@dataclass(frozen=True, slots=True)
class PiSandboxSession:
    """Durable reconnect handle for one sandbox currently hosting a PI turn.

    This is only enough information to attempt reconnection or cleanup of the
    sandbox. It is not PI-owned conversation state and it is not sufficient to
    resume a turn by itself.
    """

    # Durable Agent Host-owned session sandbox identifier.
    session_sandbox_id: str | None = None


@dataclass(frozen=True, slots=True)
class PiToolExecutionRequest:
    """One external Pi tool execution request prepared by the Node runtime.

    These requests are extracted from one PI step result and carried by Temporal
    only until the corresponding tool calls have been executed.
    """

    tool_call_id: str
    tool_name: str
    # Original arguments as emitted by PI before any worker-side normalization.
    raw_arguments: dict | list | str | int | float | bool | None
    # Arguments the worker should pass back into the tool execution boundary.
    args: dict | list | str | int | float | bool | None


@dataclass(frozen=True, slots=True)
class PiPreparedProviderRequest:
    """One external PI provider request prepared for host-side execution."""

    # Serialized PI model descriptor.
    model_json: dict
    # Serialized PI context payload containing system prompt, transcript, and tools.
    context_json: dict
    # Serialized PI stream options with auth/signal stripped.
    options_json: dict


@dataclass(frozen=True, slots=True)
class PiPreparedCompactionRequest:
    """One external PI compaction request prepared for host-side execution."""

    model_json: dict
    context_json: dict
    options_json: dict


@dataclass(frozen=True, slots=True)
class PiNormalizedAssistantEvent:
    """One normalized assistant event to feed back into PI completion."""

    event_json: dict


@dataclass(frozen=True, slots=True)
class PiCompactionResult:
    """Opaque result returned by the external compaction activity."""

    result_json: dict | list | str | int | float | bool | None


@dataclass(frozen=True, slots=True)
class PiCompletedToolCall:
    """Completed external tool execution result."""

    tool_call_id: str
    result: dict | list | str | int | float | bool | None
    is_error: bool


@dataclass(frozen=True, slots=True)
class PiWorkflowKernelState:
    """Minimal Temporal-owned handle for one in-flight PI turn."""

    session_id: str
    message_id: str
    attempt: int
    snapshot_ref: PiWorkflowSnapshotRef


@dataclass(frozen=True, slots=True)
class PiWorkflowKernelInitializeResult:
    """Result returned after bootstrapping one PI workflow turn."""

    state: PiWorkflowKernelState
    next_command_json: dict


@dataclass(frozen=True, slots=True)
class PiWorkflowKernelStepRequest:
    """Input for one deterministic PI workflow step."""

    state: PiWorkflowKernelState
    command_json: dict


@dataclass(frozen=True, slots=True)
class PiWorkflowKernelStepResult:
    """One stepped PI workflow result with external effects extracted."""

    state: PiWorkflowKernelState
    next_action: str
    events: tuple[SessionTurnEvent, ...] = ()
    tool_execution_requests: tuple[PiToolExecutionRequest, ...] = ()
    prepared_provider_request: PiPreparedProviderRequest | None = None
    prepared_compaction_request: PiPreparedCompactionRequest | None = None
    terminal_turn_result: SessionTurnResult | None = None


@dataclass(frozen=True, slots=True)
class PiTurnResumeState:
    """Legacy PI in-flight turn state kept for backward-compatible imports."""

    pi_loop_state_json: dict
    pi_next_command_json: dict
    pending_tool_execution_requests: tuple[PiToolExecutionRequest, ...] = ()
    pending_provider_request: PiPreparedProviderRequest | None = None
    pending_provider_response_events: tuple[PiNormalizedAssistantEvent, ...] = ()


@dataclass(frozen=True, slots=True)
class PiHostRuntimeState:
    """Legacy Agent Host runtime recovery state kept for older code paths."""

    session_sandbox_id: str | None = None
    version_runtime_metadata_json: dict | None = None


@dataclass(frozen=True, slots=True)
class PiSessionExecutionState:
    """Legacy envelope retained for older non-kernel execution helpers."""

    session_id: str
    message_id: str
    attempt: int
    host_runtime_state: PiHostRuntimeState
    pi_turn_state: PiTurnResumeState
    terminal_turn_result: SessionTurnResult | None = None
