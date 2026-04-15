"""Application service for durable session workflow execution steps."""

from __future__ import annotations

from copy import deepcopy
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agent_host.contracts import (
    ClaimedQueuedMessage,
    MessageResponse,
    PiWorkflowSnapshotRef,
    PreparedSessionExecution,
    SessionTurnEvent,
    SessionTurnResult,
)
from agent_host.db import Message, Session, SessionRuntimeState, SessionSandbox, Version

from .messages import MessageEventSpec
from .messages import MessageProcessingResult, MessageService

PI_RUNTIME_KIND = "pi"


class SessionExecutionService:
    """Own durable session execution state transitions for the worker."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        message_service: MessageService,
    ) -> None:
        self._session_factory = session_factory
        self._message_service = message_service

    async def claim_next_queued_message(
        self,
        session_id: str,
    ) -> ClaimedQueuedMessage | None:
        """Claim the next queued message in order for one session."""
        async with self._session_factory() as session:
            message = await self._message_service.start_next_queued_message(
                session,
                session_id=session_id,
            )
        if message is None:
            return None
        return ClaimedQueuedMessage(
            session_id=message.session_id,
            message_id=message.id,
        )

    async def prepare_session_execution(
        self,
        session_id: str,
        message_id: str,
    ) -> PreparedSessionExecution:
        """Load the pinned session/version refs for one claimed message."""
        async with self._session_factory() as session:
            session_record = await session.get(Session, session_id)
            if session_record is None:
                raise RuntimeError(f"Unknown session {session_id!r}.")

            version = await session.get(Version, session_record.version_id)
            if version is None:
                raise RuntimeError(
                    f"Session {session_id!r} is pinned to a missing version."
                )
            message = await session.get(Message, message_id)
            if message is None or message.session_id != session_id:
                raise RuntimeError(
                    f"Unknown message {message_id!r} for session {session_id!r}."
                )
            session_sandbox_result = await session.execute(
                select(SessionSandbox).where(SessionSandbox.session_id == session_id)
            )
            session_sandbox = session_sandbox_result.scalar_one_or_none()
            runtime_state = await session.get(SessionRuntimeState, session_id)

            snapshot_ref: PiWorkflowSnapshotRef | None = None
            if (
                runtime_state is not None
                and runtime_state.runtime_kind == PI_RUNTIME_KIND
                and runtime_state.snapshot_object_key is not None
            ):
                snapshot_ref = PiWorkflowSnapshotRef(
                    bucket=runtime_state.snapshot_bucket,
                    object_key=runtime_state.snapshot_object_key,
                )

            return PreparedSessionExecution(
                session_id=session_id,
                message_id=message_id,
                attempt=message.attempt,
                version_id=version.id,
                message_parts=deepcopy(message.parts),
                version_runtime_metadata_json=deepcopy(version.runtime_metadata_json),
                llm_config_json=_extract_llm_config_json(version.manifest_json),
                execution_backend_id=version.execution_backend_id,
                session_sandbox_id=(
                    None if session_sandbox is None else session_sandbox.id
                ),
                snapshot_ref=snapshot_ref,
            )

    async def persist_pi_kernel_progress(
        self,
        *,
        session_id: str,
        message_id: str,
        snapshot_ref: PiWorkflowSnapshotRef,
        events: tuple[SessionTurnEvent, ...] = (),
    ) -> None:
        """Persist the current PI snapshot ref plus any emitted events."""
        async with self._session_factory() as session:
            session_record = await session.get(
                Session,
                session_id,
                with_for_update=True,
            )
            if session_record is None:
                raise RuntimeError(f"Unknown session {session_id!r}.")

            runtime_state = await session.get(
                SessionRuntimeState,
                session_id,
                with_for_update=True,
            )
            if runtime_state is None:
                runtime_state = SessionRuntimeState(
                    session_id=session_id,
                    runtime_kind=PI_RUNTIME_KIND,
                    snapshot_bucket=snapshot_ref.bucket,
                    snapshot_object_key=snapshot_ref.object_key,
                    updated_at=datetime.now(tz=UTC),
                )
                session.add(runtime_state)
            elif runtime_state.runtime_kind != PI_RUNTIME_KIND:
                raise RuntimeError(
                    f"Session {session_id!r} uses unsupported runtime {runtime_state.runtime_kind!r}."
                )
            else:
                runtime_state.snapshot_bucket = snapshot_ref.bucket
                runtime_state.snapshot_object_key = snapshot_ref.object_key
                runtime_state.updated_at = datetime.now(tz=UTC)

            if events:
                await self._message_service.append_processing_events(
                    session,
                    session_id=session_id,
                    message_id=message_id,
                    events=tuple(
                        MessageEventSpec(
                            event_type=event.event_type,
                            data=deepcopy(event.data),
                        )
                        for event in events
                    ),
                    commit=False,
                )

            await session.commit()

    async def complete_processed_message(
        self,
        session_id: str,
        message_id: str,
        result: SessionTurnResult,
    ) -> MessageResponse:
        """Persist the terminal state for one claimed message."""
        processing_result = MessageProcessingResult(
            status=result.status,
            output=deepcopy(result.output),
            events=tuple(
                MessageEventSpec(
                    event_type=event.event_type,
                    data=deepcopy(event.data),
                )
                for event in result.events
            ),
        )
        async with self._session_factory() as session:
            return await self._message_service.complete_processed_message(
                session,
                session_id=session_id,
                message_id=message_id,
                result=processing_result,
            )


def _extract_llm_config_json(manifest_json: object) -> dict | None:
    if not isinstance(manifest_json, dict):
        return None
    llm_config = manifest_json.get("llm")
    if not isinstance(llm_config, dict):
        return None
    return deepcopy(llm_config)
