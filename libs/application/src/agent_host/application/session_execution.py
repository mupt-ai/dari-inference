"""Application service for durable session workflow execution steps."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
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
from agent_host.domain import build_session_runtime_object_key
from agent_host.execution import ObjectStore

from .messages import MessageEventSpec
from .messages import MessageProcessingResult, MessageService

PI_RUNTIME_KIND = "pi"
PI_SESSION_FILE_CONTENT_TYPE = "application/jsonl"


@dataclass(frozen=True, slots=True)
class LoadedPiRuntimeState:
    """Loaded runtime metadata plus canonical session-file contents."""

    session_file_text: str | None
    bucket: str | None
    object_key: str | None


class SessionExecutionService:
    """Own durable session execution state transitions for the worker."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        message_service: MessageService,
        object_store: ObjectStore | None = None,
        runtime_state_bucket: str | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._message_service = message_service
        self._object_store = object_store
        self._runtime_state_bucket = runtime_state_bucket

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
                manifest_json=deepcopy(version.manifest_json),
                message_parts=deepcopy(message.parts),
                version_runtime_metadata_json=deepcopy(version.runtime_metadata_json),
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
                    session_file_bucket=None,
                    session_file_object_key=None,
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

    async def load_pi_runtime_state(
        self,
        session_id: str,
    ) -> LoadedPiRuntimeState:
        """Load canonical PI runtime artifacts for one session."""
        async with self._session_factory() as session:
            runtime_state = await session.get(SessionRuntimeState, session_id)
            if runtime_state is None:
                return LoadedPiRuntimeState(
                    session_file_text=None,
                    bucket=None,
                    object_key=None,
                )

            if runtime_state.runtime_kind != PI_RUNTIME_KIND:
                raise RuntimeError(
                    f"Session {session_id!r} uses unsupported runtime {runtime_state.runtime_kind!r}."
                )

            if (
                runtime_state.session_file_bucket is None
                or runtime_state.session_file_object_key is None
            ):
                return LoadedPiRuntimeState(
                    session_file_text=None,
                    bucket=None,
                    object_key=None,
                )

            bucket = runtime_state.session_file_bucket
            object_key = runtime_state.session_file_object_key

        object_store = self._require_object_store()
        return LoadedPiRuntimeState(
            session_file_text=await self._read_text_object(
                object_store=object_store,
                bucket=bucket,
                object_key=object_key,
            ),
            bucket=bucket,
            object_key=object_key,
        )

    async def persist_pi_boundary(
        self,
        *,
        session_id: str,
        message_id: str,
        session_file_text: str | None,
        events: tuple[SessionTurnEvent, ...] = (),
    ) -> None:
        """Persist one PI boundary's canonical session file and durable events."""
        if session_file_text is not None:
            object_store = self._require_object_store()
            runtime_state_bucket = self._require_runtime_state_bucket()
            object_key = build_session_runtime_object_key(session_id, PI_RUNTIME_KIND)
            await object_store.write_object(
                bucket=runtime_state_bucket,
                object_key=object_key,
                content_type=PI_SESSION_FILE_CONTENT_TYPE,
                payload=session_file_text.encode("utf-8"),
            )
        else:
            runtime_state_bucket = None
            object_key = None

        if session_file_text is None and not events:
            return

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
                    session_file_bucket=None,
                    session_file_object_key=None,
                    updated_at=datetime.now(tz=UTC),
                )
                session.add(runtime_state)
            elif runtime_state.runtime_kind != PI_RUNTIME_KIND:
                raise RuntimeError(
                    f"Session {session_id!r} uses unsupported runtime {runtime_state.runtime_kind!r}."
                )

            if session_file_text is not None:
                runtime_state.session_file_bucket = runtime_state_bucket
                runtime_state.session_file_object_key = object_key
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

    def _require_object_store(self) -> ObjectStore:
        if self._object_store is None:
            raise RuntimeError("PI runtime state storage is not configured.")
        return self._object_store

    def _require_runtime_state_bucket(self) -> str:
        if self._runtime_state_bucket is None:
            raise RuntimeError("PI runtime state bucket is not configured.")
        return self._runtime_state_bucket

    async def _read_text_object(
        self,
        *,
        object_store: ObjectStore,
        bucket: str,
        object_key: str,
    ) -> str:
        chunks: list[bytes] = []
        async for chunk in object_store.read_object_chunks(
            bucket=bucket,
            object_key=object_key,
        ):
            chunks.append(chunk)

        try:
            return b"".join(chunks).decode("utf-8")
        except UnicodeDecodeError as exc:
            raise RuntimeError(
                "Stored PI session file is not valid UTF-8 text."
            ) from exc
