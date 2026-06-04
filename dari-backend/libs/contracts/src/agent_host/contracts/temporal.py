"""Temporal workflow and session-bootstrap contracts."""

from dataclasses import dataclass, replace

from .runtime import (
    RuntimeCustomServerConfig,
    RuntimeExternalCustomTool,
    RuntimeManagedCustomTool,
    RuntimeManagedSkill,
    RuntimeStateRef,
    RuntimeToolExecutionContext,
    RuntimeTurnPrepared,
)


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
class ExternalToolResultSignal:
    """Validated external tool result submitted by the API caller."""

    session_id: str
    message_id: str
    tool_call_id: str
    result: dict | list | str | int | float | bool | None
    is_error: bool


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
    harness_kind: str
    harness_protocol: str
    message_parts: list[dict]
    version_runtime_metadata_json: dict | None
    custom_server: RuntimeCustomServerConfig | None = None
    built_in_tool_names: tuple[str, ...] = ()
    session_sandbox_id: str | None = None
    state_ref: RuntimeStateRef | None = None
    llm_config_json: dict | None = None
    managed_skills: tuple[RuntimeManagedSkill, ...] = ()
    managed_custom_tools: tuple[RuntimeManagedCustomTool, ...] = ()
    external_custom_tools: tuple[RuntimeExternalCustomTool, ...] = ()
    organization_id: str | None = None
    created_by_user_id: str | None = None

    def as_runtime_turn_prepared(self) -> RuntimeTurnPrepared:
        """Return only the fields required to advance a runtime turn."""
        return RuntimeTurnPrepared(
            session_id=self.session_id,
            message_id=self.message_id,
            attempt=self.attempt,
            harness_kind=self.harness_kind,
            harness_protocol=self.harness_protocol,
            custom_server=self.custom_server,
            built_in_tool_names=self.built_in_tool_names,
            message_parts=self.message_parts,
            version_runtime_metadata_json=_runtime_turn_metadata(
                self.version_runtime_metadata_json
            ),
            state_ref=self.state_ref,
            llm_config_json=_runtime_turn_llm_config(self.llm_config_json),
            llm_retry_policy_json=_runtime_turn_llm_retry_policy(self.llm_config_json),
            managed_skills=self.managed_skills,
            managed_custom_tools=self.managed_custom_tools,
            external_custom_tools=self.external_custom_tools,
        )

    def as_tool_execution_context(self) -> RuntimeToolExecutionContext:
        """Return only the fields required to acquire and use a session sandbox."""
        return RuntimeToolExecutionContext(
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


def _runtime_turn_llm_config(llm_config: dict | None) -> dict | None:
    """Drop host-only LLM credential references before handing a turn to a runtime."""
    if not isinstance(llm_config, dict):
        return None
    return {
        key: llm_config[key]
        for key in ("provider", "model", "base_url")
        if key in llm_config
    }


def _runtime_turn_llm_retry_policy(llm_config: dict | None) -> dict | None:
    """Return host-only LLM retry settings for Temporal provider activities."""
    if not isinstance(llm_config, dict):
        return None
    retry_policy = llm_config.get("retry_policy")
    if not isinstance(retry_policy, dict):
        return None
    return dict(retry_policy)


def _runtime_turn_metadata(runtime_metadata: dict | None) -> dict | None:
    """Drop host-only runtime metadata before handing a turn to a runtime."""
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
