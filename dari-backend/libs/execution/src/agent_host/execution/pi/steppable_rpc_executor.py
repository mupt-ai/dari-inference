"""Advance upstream Pi steppable RPC inside a session sandbox."""

from __future__ import annotations

import contextlib
from typing import Any

from agent_host.contracts import (
    RuntimeAdvanceRequest,
    RuntimeAdvanceResult,
    RuntimeAdvanceState,
    PreparedSessionExecution,
    SessionTurnEvent,
)

from agent_host.contracts.helpers.event_payloads import bound_event_data
from agent_host.contracts.helpers.payload_fields import require_dict

from ..runtime.environment import SessionRuntimeEnvironmentResolver
from ..sandboxes.backends import SessionSandboxAcquireResult
from ..sandboxes.sessions import SessionSandboxManager
from .context_compaction import (
    automatic_context_compaction_input,
    manual_compaction_input_from_user_message,
    should_compact_before_provider_call,
)
from ..llm.provider_request_refs import store_provider_request_by_ref_in_next_action
from .snapshot_store import ObjectStorePiWorkflowSnapshotStore
from .steppable_runtime import PiSandboxRpcRuntime, PiSandboxRpcStartError
from .tool_payload_refs import (
    resolve_tool_result_refs,
    store_tool_input_by_ref_in_next_action,
)


class PiRuntimeRpcExecutor:
    """Orchestrate one Pi steppable advance against a session sandbox."""

    def __init__(
        self,
        *,
        session_sandbox_manager: SessionSandboxManager,
        runtime_environment_resolver: SessionRuntimeEnvironmentResolver,
        snapshot_store: ObjectStorePiWorkflowSnapshotStore,
        timeout_seconds: int = 1800,
        pi_ai_import: str | None = None,
    ) -> None:
        self._session_sandbox_manager = session_sandbox_manager
        self._runtime_environment_resolver = runtime_environment_resolver
        self._snapshot_store = snapshot_store
        self._pi_ai_import = pi_ai_import
        self._runtime = PiSandboxRpcRuntime(timeout_seconds=timeout_seconds)

    async def advance(
        self,
        *,
        prepared: PreparedSessionExecution,
        request: RuntimeAdvanceRequest,
    ) -> RuntimeAdvanceResult:
        runtime_environment = (
            await self._runtime_environment_resolver.build_sandbox_environment(
                prepared.session_id
            )
        )
        if self._pi_ai_import:
            runtime_environment = {
                **runtime_environment,
                "DARI_PI_AI_IMPORT": self._pi_ai_import,
            }
        acquisition = await self._acquire_and_start(
            prepared=prepared,
            runtime_environment=runtime_environment,
        )
        sandbox = acquisition.sandbox

        if request.state.state_ref is not None:
            snapshot = await self._snapshot_store.read_steppable_snapshot(
                request.state.state_ref
            )
            await self._runtime.request(
                sandbox,
                {"type": "restore", "snapshot": snapshot.snapshot},
            )

        advance_input = await resolve_tool_result_refs(
            snapshot_store=self._snapshot_store,
            payload=request.input_json,
        )
        if not isinstance(advance_input, dict):
            raise RuntimeError("Pi steppable advance input must resolve to an object.")
        result, events = await self._advance_runtime(
            sandbox,
            manual_compaction_input_from_user_message(advance_input) or advance_input,
        )
        state_json = require_dict(result, "state", label="Pi steppable RPC field")
        state_ref = await self._snapshot_store.write_steppable_snapshot(
            session_id=request.state.session_id,
            snapshot=state_json,
        )
        next_action = require_dict(result, "nextAction", label="Pi steppable RPC field")
        next_action = await store_tool_input_by_ref_in_next_action(
            snapshot_store=self._snapshot_store,
            session_id=request.state.session_id,
            next_action=next_action,
            external_tool_names=frozenset(
                tool.name for tool in prepared.external_custom_tools
            ),
        )
        next_action = await store_provider_request_by_ref_in_next_action(
            snapshot_store=self._snapshot_store,
            session_id=request.state.session_id,
            next_action=next_action,
        )
        return RuntimeAdvanceResult(
            state=RuntimeAdvanceState(
                session_id=request.state.session_id,
                message_id=request.state.message_id,
                attempt=request.state.attempt,
                state_ref=state_ref,
            ),
            events=events,
            next_action_json=next_action,
        )

    async def _advance_runtime(
        self,
        sandbox: object,
        advance_input: dict[str, object],
    ) -> tuple[dict[str, Any], tuple[SessionTurnEvent, ...]]:
        result = await self._advance_once(sandbox, advance_input)
        events = _normalize_events(result.get("events"))
        next_action = require_dict(result, "nextAction", label="Pi steppable RPC field")
        if should_compact_before_provider_call(next_action):
            result = await self._advance_once(
                sandbox,
                automatic_context_compaction_input(),
            )
            events.extend(_normalize_events(result.get("events")))
        return result, tuple(events)

    async def _advance_once(
        self,
        sandbox: object,
        advance_input: dict[str, object],
    ) -> dict[str, Any]:
        response = await self._runtime.request(
            sandbox,
            {"type": "advance", "input": advance_input},
        )
        return require_dict(response, "data", label="Pi steppable RPC field")

    async def _acquire_and_start(
        self,
        *,
        prepared: PreparedSessionExecution,
        runtime_environment: dict[str, str],
    ) -> SessionSandboxAcquireResult:
        acquisition = (
            await self._session_sandbox_manager.acquire_for_prepared_execution(
                prepared,
                runtime_environment=runtime_environment,
            )
        )
        try:
            await self._runtime.install(acquisition.sandbox)
            await self._runtime.ensure_started(
                acquisition.sandbox,
                runtime_environment=runtime_environment,
                prepared=prepared,
            )
            return acquisition
        except PiSandboxRpcStartError:
            if acquisition.provisioned:
                raise
            with contextlib.suppress(Exception):
                await self._session_sandbox_manager.terminate_session_sandbox(
                    acquisition.session_sandbox_id
                )
            fresh = await self._session_sandbox_manager.acquire_for_prepared_execution(
                prepared,
                runtime_environment=runtime_environment,
            )
            await self._runtime.install(fresh.sandbox)
            await self._runtime.ensure_started(
                fresh.sandbox,
                runtime_environment=runtime_environment,
                prepared=prepared,
            )
            return fresh


def _normalize_events(payload: object) -> list[SessionTurnEvent]:
    if not isinstance(payload, list):
        return []
    events: list[SessionTurnEvent] = []
    for item in payload:
        if isinstance(item, dict) and isinstance(item.get("type"), str):
            event_type = item["type"]
            data = dict(item)
            data.pop("type", None)
            events.append(
                SessionTurnEvent(
                    event_type=f"pi.{event_type}",
                    data=bound_event_data(data),
                )
            )
    return events
