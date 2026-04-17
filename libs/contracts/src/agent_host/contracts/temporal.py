"""Temporal workflow contracts."""

from dataclasses import dataclass, replace

from .manifest import AgentManifest, CustomTool


def _extract_main_custom_tools(
    manifest_json: dict | None,
) -> tuple[CustomTool, ...]:
    if not manifest_json:
        return ()
    try:
        manifest = AgentManifest.from_stored_object(manifest_json)
    except ValueError:
        # Tolerate partial manifests (e.g. legacy history fragments). Callers
        # that depend on main custom tools will see an empty tuple and fall
        # through to built-in tool handling.
        return ()
    return tuple(
        tool for tool in manifest.custom_tools if tool.execution_mode == "main"
    )


@dataclass(frozen=True, slots=True)
class SessionWorkflowInput:
    """Startup payload for one durable session workflow."""

    session_id: str
    idle_timeout_seconds: int | None = None
    pi_kernel_task_queue: str | None = None
    continue_as_new_after_messages: int | None = None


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
class PiManagedCustomTool:
    """One managed custom tool registration passed into the Pi bootstrap."""

    name: str
    description: str
    input_schema_json: dict


@dataclass(frozen=True, slots=True)
class PreparedSessionExecution:
    """Workflow-local session execution refs prepared for one claimed message.

    This is the worker's immutable turn bootstrap bundle. Downstream activities
    should usually receive only a narrower request derived from this object.
    """

    session_id: str
    message_id: str
    attempt: int
    version_id: str
    message_parts: list[dict]
    # Agent Host-managed runtime config copied from the pinned version.
    # This is used to construct or reconstruct the runtime environment and is not
    # PI session state.
    version_runtime_metadata_json: dict | None
    session_sandbox_id: str | None = None
    snapshot_ref: PiWorkflowSnapshotRef | None = None
    # Legacy manifest copy retained for backward-compatible payload decoding and
    # projected skill bootstrap.
    manifest_json: dict | None = None
    # Narrow LLM config extracted from the manifest for PI kernel bootstrap.
    llm_config_json: dict | None = None
    projected_skills_archive_base64: str | None = None
    projected_skills_root: str | None = None
    managed_custom_tools: tuple[PiManagedCustomTool, ...] = ()

    def as_kernel_initialize_request(self) -> "PiWorkflowKernelInitializeRequest":
        """Return only the fields required to bootstrap the PI kernel state."""
        return PiWorkflowKernelInitializeRequest(
            session_id=self.session_id,
            message_id=self.message_id,
            attempt=self.attempt,
            message_parts=self.message_parts,
            version_runtime_metadata_json=self.version_runtime_metadata_json,
            snapshot_ref=self.snapshot_ref,
            manifest_json=self.manifest_json,
            llm_config_json=self.llm_config_json,
            projected_skills_archive_base64=self.projected_skills_archive_base64,
            projected_skills_root=self.projected_skills_root,
            managed_custom_tools=self.managed_custom_tools,
        )

    def as_tool_execution_context(self) -> "PiToolExecutionContext":
        """Return only the fields required to acquire and use a session sandbox."""
        return PiToolExecutionContext(
            session_id=self.session_id,
            message_id=self.message_id,
            attempt=self.attempt,
            version_id=self.version_id,
            session_sandbox_id=self.session_sandbox_id,
            projected_skills_archive_base64=self.projected_skills_archive_base64,
            projected_skills_root=self.projected_skills_root,
            main_custom_tools=_extract_main_custom_tools(self.manifest_json),
        )

    def as_sandbox_provisioning_request(
        self,
    ) -> "PiSandboxProvisioningRequest":
        """Return only the fields required to provision the session sandbox."""
        return PiSandboxProvisioningRequest(
            session_id=self.session_id,
            message_id=self.message_id,
            attempt=self.attempt,
            version_id=self.version_id,
            message_parts=self.message_parts,
            session_sandbox_id=self.session_sandbox_id,
            projected_skills_archive_base64=self.projected_skills_archive_base64,
            projected_skills_root=self.projected_skills_root,
        )

    def with_session_sandbox_id(
        self, session_sandbox_id: str
    ) -> "PreparedSessionExecution":
        """Return a copy pinned to one provisioned session sandbox."""
        return replace(self, session_sandbox_id=session_sandbox_id)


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
class PiToolExecutionContext:
    """Minimal sandbox acquisition context for one PI tool execution.

    Carries only what the tool-call activity actually reads: sandbox acquisition
    refs, projected-skill materialization refs, and the subset of manifest custom
    tools (execution_mode == "main") that the worker dispatches inside the
    sandbox. The full manifest, llm config, managed-tool schemas, and message
    parts are deliberately excluded — they're used upstream of the tool call.
    """

    session_id: str
    message_id: str
    attempt: int
    version_id: str
    session_sandbox_id: str | None = None
    projected_skills_archive_base64: str | None = None
    projected_skills_root: str | None = None
    main_custom_tools: tuple[CustomTool, ...] = ()


@dataclass(frozen=True, slots=True)
class PiSandboxProvisioningRequest:
    """Inputs required to provision one session sandbox for a turn.

    The provision activity needs sandbox acquisition refs plus the message parts
    (used to materialize user-supplied attachments on first provision). It does
    not need the manifest, llm config, or snapshot ref — those are used by the
    PI kernel bootstrap and tool-call activities, not by provisioning.
    """

    session_id: str
    message_id: str
    attempt: int
    version_id: str
    message_parts: list[dict]
    session_sandbox_id: str | None = None
    projected_skills_archive_base64: str | None = None
    projected_skills_root: str | None = None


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
class PiWorkflowKernelInitializeRequest:
    """Minimal payload required to bootstrap one PI workflow turn."""

    session_id: str
    message_id: str
    attempt: int
    message_parts: list[dict]
    version_runtime_metadata_json: dict | None
    snapshot_ref: PiWorkflowSnapshotRef | None = None
    manifest_json: dict | None = None
    llm_config_json: dict | None = None
    projected_skills_archive_base64: str | None = None
    projected_skills_root: str | None = None
    managed_custom_tools: tuple[PiManagedCustomTool, ...] = ()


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
