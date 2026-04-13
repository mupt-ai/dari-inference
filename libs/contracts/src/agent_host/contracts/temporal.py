"""Temporal workflow contracts."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class SessionWorkflowInput:
    """Startup payload for one durable session workflow."""

    session_id: str
    idle_timeout_seconds: int | None = None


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
    message_metadata: dict | None
    # Agent Host-managed runtime config copied from the pinned version.
    # This is used to construct or reconstruct the runtime environment and is not
    # PI session state.
    version_runtime_metadata_json: dict | None
    execution_backend_id: str | None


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

    # Provider-issued sandbox identifier.
    sandbox_id: str
    # Sandbox provider/backend name associated with `sandbox_id`.
    backend_name: str
    # Execution backend pinned on the published version.
    execution_backend_id: str | None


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
class PiNormalizedAssistantEvent:
    """One normalized assistant event to feed back into PI completion."""

    event_json: dict


@dataclass(frozen=True, slots=True)
class PiTurnResumeState:
    """PI-owned in-flight turn state needed to resume one current turn.

    This is the actual state returned by PI's step/session API that the worker
    must feed back into the next step boundary. It is separate from Agent Host's
    sandbox/runtime recovery metadata and separate from PI's durable `.jsonl`
    session transcript.
    """

    # Serialized PI `SessionLoopState` for the current in-flight turn.
    pi_loop_state_json: dict
    # Serialized PI `SessionStepCommand` to feed back into the next step boundary.
    pi_next_command_json: dict
    # Tool calls prepared by the most recent PI step and not yet executed.
    pending_tool_execution_requests: tuple[PiToolExecutionRequest, ...] = ()
    # Host-executed provider request prepared by the most recent PI step.
    pending_provider_request: PiPreparedProviderRequest | None = None
    # Normalized provider response events prepared for `complete_provider_response`.
    pending_provider_response_events: tuple[PiNormalizedAssistantEvent, ...] = ()


@dataclass(frozen=True, slots=True)
class PiHostRuntimeState:
    """Agent Host-owned runtime recovery state for one in-flight PI turn.

    None of this is PI-owned state. It exists so the worker can reconnect to an
    existing sandbox or rebuild a replacement sandbox if the old one disappears.
    """

    # Last known sandbox identity for the active turn. If the sandbox still exists,
    # the worker reconnects to it; if not, it may create a replacement sandbox.
    sandbox_id: str
    # Sandbox provider/backend name associated with `sandbox_id`.
    sandbox_backend_name: str
    # Execution backend pinned on the published version.
    execution_backend_id: str | None
    # Agent Host runtime metadata copied from the pinned version so the worker can
    # rebuild a sandbox mid-turn if necessary. This is not PI-owned state.
    version_runtime_metadata_json: dict | None = None


@dataclass(frozen=True, slots=True)
class PiSessionExecutionState:
    """Temporal-owned envelope for one in-flight PI turn.

    This separates:

    - PI turn resume state: `pi_turn_state`
    - Agent Host runtime/sandbox recovery state: `host_runtime_state`

    It still does not contain PI's durable `.jsonl` session transcript or any
    boundary outputs like `coreEvents`, `sessionEvents`, `sessionOps`, or
    `providerRequestPayload`.
    """

    session_id: str
    message_id: str
    attempt: int
    # Agent Host-owned runtime/sandbox recovery metadata.
    host_runtime_state: PiHostRuntimeState
    # PI-owned in-flight turn resume state.
    pi_turn_state: PiTurnResumeState
    # Normalized terminal result once the turn has completed. This is present only
    # at the end of the turn and is then persisted into the platform message model.
    terminal_turn_result: SessionTurnResult | None = None
