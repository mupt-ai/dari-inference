"""Advance upstream PI steppable RPC inside a session sandbox."""

from __future__ import annotations


from agent_host.contracts import (
    PiSteppableAdvanceRequest,
    PiSteppableAdvanceResult,
    PiSteppableState,
    PreparedSessionExecution,
    SessionTurnEvent,
)

from agent_host.contracts.payload_helpers import require_dict

from ..runtime.environment import SessionRuntimeEnvironmentResolver
from ..sandboxes.sessions import SessionSandboxManager
from .provider_request_refs import store_provider_request_by_ref_in_next_action
from .snapshot_store import ObjectStorePiWorkflowSnapshotStore
from .steppable_runtime import PiSandboxRpcRuntime
from .tool_payload_refs import (
    resolve_tool_result_refs,
    store_tool_input_by_ref_in_next_action,
)


class PiSteppableRpcExecutor:
    """Orchestrate one PI steppable advance against a session sandbox."""

    def __init__(
        self,
        *,
        session_sandbox_manager: SessionSandboxManager,
        runtime_environment_resolver: SessionRuntimeEnvironmentResolver,
        snapshot_store: ObjectStorePiWorkflowSnapshotStore,
        timeout_seconds: int = 1800,
    ) -> None:
        self._session_sandbox_manager = session_sandbox_manager
        self._runtime_environment_resolver = runtime_environment_resolver
        self._snapshot_store = snapshot_store
        self._runtime = PiSandboxRpcRuntime(timeout_seconds=timeout_seconds)

    async def advance(
        self,
        *,
        prepared: PreparedSessionExecution,
        request: PiSteppableAdvanceRequest,
    ) -> PiSteppableAdvanceResult:
        runtime_environment = (
            await self._runtime_environment_resolver.build_sandbox_environment(
                prepared.session_id
            )
        )
        acquisition = (
            await self._session_sandbox_manager.acquire_for_prepared_execution(
                prepared,
                runtime_environment=runtime_environment,
            )
        )
        sandbox = acquisition.sandbox
        await self._runtime.install(sandbox)
        await self._runtime.ensure_started(
            sandbox,
            runtime_environment=runtime_environment,
            prepared=prepared,
        )

        if request.state.snapshot_ref is not None:
            snapshot = await self._snapshot_store.read_steppable_snapshot(
                request.state.snapshot_ref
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
            raise RuntimeError("PI steppable advance input must resolve to an object.")
        response = await self._runtime.request(
            sandbox,
            {"type": "advance", "input": advance_input},
        )
        result = require_dict(response, "data", label="PI steppable RPC field")
        state_json = require_dict(result, "state", label="PI steppable RPC field")
        snapshot_ref = await self._snapshot_store.write_steppable_snapshot(
            session_id=request.state.session_id,
            snapshot=state_json,
        )
        next_action = require_dict(result, "nextAction", label="PI steppable RPC field")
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
        events = tuple(_normalize_events(result.get("events")))
        return PiSteppableAdvanceResult(
            state=PiSteppableState(
                session_id=request.state.session_id,
                message_id=request.state.message_id,
                attempt=request.state.attempt,
                snapshot_ref=snapshot_ref,
            ),
            events=events,
            next_action_json=next_action,
        )


def _normalize_events(payload: object) -> list[SessionTurnEvent]:
    if not isinstance(payload, list):
        return []
    events: list[SessionTurnEvent] = []
    for item in payload:
        if isinstance(item, dict) and isinstance(item.get("type"), str):
            event_type = item["type"]
            data = dict(item)
            data.pop("type", None)
            events.append(SessionTurnEvent(event_type=f"pi.{event_type}", data=data))
    return events
