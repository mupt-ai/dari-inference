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
    """Version-pinned execution refs prepared for one claimed message."""

    session_id: str
    message_id: str
    attempt: int
    version_id: str
    manifest_json: dict
    message_parts: list[dict]
    message_metadata: dict | None
    runtime_metadata_json: dict | None
    execution_backend_id: str | None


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


@dataclass(frozen=True, slots=True)
class PiSandboxSession:
    """Durable ref for one resumable Pi sandbox session."""

    sandbox_id: str
    backend_name: str
    execution_backend_id: str | None


@dataclass(frozen=True, slots=True)
class PiToolExecutionRequest:
    """One external Pi tool execution request prepared by the Node runtime."""

    tool_call_id: str
    tool_name: str
    raw_arguments: dict | list | str | int | float | bool | None
    args: dict | list | str | int | float | bool | None


@dataclass(frozen=True, slots=True)
class PiSessionExecutionState:
    """Persisted Pi managed-runtime state across activity boundaries."""

    session_id: str
    message_id: str
    attempt: int
    sandbox_id: str
    sandbox_backend_name: str
    execution_backend_id: str | None
    loop_state_json: dict
    next_command_json: dict
    pending_tool_requests: tuple[PiToolExecutionRequest, ...] = ()
    terminal_result: SessionTurnResult | None = None
    runtime_metadata_json: dict | None = None
