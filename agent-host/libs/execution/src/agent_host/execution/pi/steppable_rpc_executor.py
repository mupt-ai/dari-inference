"""Advance upstream PI steppable RPC inside a session sandbox."""

from __future__ import annotations

from typing import Any

from agent_host.contracts import (
    PiSteppableAdvanceRequest,
    PiSteppableAdvanceResult,
    PiSteppableState,
    PreparedSessionExecution,
    SessionTurnEvent,
)

from ..runtime.environment import SessionRuntimeEnvironmentResolver
from ..sandboxes.sessions import SessionSandboxManager
from .snapshot_store import ObjectStorePiWorkflowSnapshotStore
from .steppable_runtime import PiSandboxRpcRuntime


class PiSteppableRpcExecutor:
    """Orchestrate one PI steppable advance against a session sandbox."""

    def __init__(
        self,
        *,
        session_sandbox_manager: SessionSandboxManager,
        runtime_environment_resolver: SessionRuntimeEnvironmentResolver,
        snapshot_store: ObjectStorePiWorkflowSnapshotStore,
        timeout_seconds: int = 1800,
        pi_sdk_import: str | None = None,
    ) -> None:
        self._session_sandbox_manager = session_sandbox_manager
        self._runtime_environment_resolver = runtime_environment_resolver
        self._snapshot_store = snapshot_store
        self._runtime = PiSandboxRpcRuntime(
            timeout_seconds=timeout_seconds,
            pi_sdk_import=pi_sdk_import,
        )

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

        response = await self._runtime.request(
            sandbox,
            {"type": "advance", "input": request.input_json},
        )
        result = _require_dict(response, "data")
        state_json = _require_dict(result, "state")
        snapshot_ref = await self._snapshot_store.write_steppable_snapshot(
            session_id=request.state.session_id,
            snapshot=state_json,
        )
        next_action = _require_dict(result, "nextAction")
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


def _require_dict(payload: dict[str, Any], key: str) -> dict[str, Any]:
    value = payload.get(key)
    if not isinstance(value, dict):
        raise RuntimeError(f"PI steppable RPC field {key!r} must be an object.")
    return value
