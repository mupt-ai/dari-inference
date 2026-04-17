"""Application service for durable session workflow execution steps."""

from __future__ import annotations

import base64
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import PurePosixPath

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agent_host.contracts import (
    AgentManifest,
    ClaimedQueuedMessage,
    MessageResponse,
    PiWorkflowSnapshotRef,
    PreparedSessionExecution,
    SessionTurnEvent,
    SessionTurnResult,
)
from agent_host.db import (
    File,
    Message,
    Session,
    SessionRuntimeState,
    SessionSandbox,
    SourceSnapshot,
    Version,
    lookup_file_for_principal,
)
from agent_host.domain import normalize_uploaded_filename
from agent_host.execution import (
    ObjectStore,
    build_managed_custom_tools,
    build_projected_skills_archive,
    build_projected_skills_root,
)

from .messages import MessageEventSpec
from .messages import MessageProcessingResult, MessageService

PI_RUNTIME_KIND = "pi"
_SESSION_UPLOADS_ROOT = PurePosixPath(".dari") / "uploads"
_SUPPORTED_IMAGE_CONTENT_TYPES = frozenset(
    {
        "image/gif",
        "image/jpeg",
        "image/jpg",
        "image/png",
        "image/webp",
    }
)


class SessionExecutionService:
    """Own durable session execution state transitions for the worker."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        message_service: MessageService,
        object_store: ObjectStore,
    ) -> None:
        self._session_factory = session_factory
        self._message_service = message_service
        self._object_store = object_store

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
            prepared_message_parts = await self._prepare_message_parts(
                session,
                parts=message.parts,
                principal_id=session_record.organization_id,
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

            manifest_json = deepcopy(version.manifest_json)
            manifest = AgentManifest.from_stored_object(manifest_json)
            source_archive_bytes = await self._read_source_bundle_bytes(
                session=session,
                version=version,
                manifest=manifest,
            )
            (
                projected_skills_archive_base64,
                projected_skills_root,
            ) = await self._build_projected_skills_payload(
                version=version,
                manifest=manifest,
                source_archive_bytes=source_archive_bytes,
            )
            managed_custom_tools = self._build_managed_custom_tools_payload(
                manifest=manifest,
                source_archive_bytes=source_archive_bytes,
            )
            return PreparedSessionExecution(
                session_id=session_id,
                message_id=message_id,
                attempt=message.attempt,
                version_id=version.id,
                message_parts=prepared_message_parts,
                version_runtime_metadata_json=deepcopy(version.runtime_metadata_json),
                manifest_json=manifest_json,
                llm_config_json=_extract_llm_config_json(version.manifest_json),
                session_sandbox_id=(
                    None if session_sandbox is None else session_sandbox.id
                ),
                snapshot_ref=snapshot_ref,
                projected_skills_archive_base64=projected_skills_archive_base64,
                projected_skills_root=projected_skills_root,
                managed_custom_tools=managed_custom_tools,
            )

    async def _read_source_bundle_bytes(
        self,
        *,
        session: AsyncSession,
        version: Version,
        manifest: AgentManifest,
    ) -> bytes | None:
        if not manifest.skills and not any(
            tool.execution_mode == "main" for tool in manifest.custom_tools
        ):
            return None
        if version.source_snapshot_id is None:
            raise RuntimeError(
                "Bundle-backed managed skills or tools require the version to pin a source snapshot."
            )
        source_snapshot = await session.get(SourceSnapshot, version.source_snapshot_id)
        if source_snapshot is None:
            raise RuntimeError(
                f"Version {version.id!r} references missing source snapshot {version.source_snapshot_id!r}."
            )

        archive_bytes = bytearray()
        async for chunk in self._object_store.read_object_chunks(
            bucket=source_snapshot.bucket,
            object_key=version.source_bundle_key,
        ):
            archive_bytes.extend(chunk)
        return bytes(archive_bytes)

    async def _build_projected_skills_payload(
        self,
        *,
        version: Version,
        manifest: AgentManifest,
        source_archive_bytes: bytes | None,
    ) -> tuple[str | None, str | None]:
        if not manifest.skills:
            return None, None
        if source_archive_bytes is None:
            raise RuntimeError(
                "Projected bundle skills require the version to pin a source snapshot."
            )

        projected_archive = build_projected_skills_archive(
            source_archive_bytes=source_archive_bytes,
            manifest=manifest,
        )
        if projected_archive is None:
            return None, None
        return (
            base64.b64encode(projected_archive).decode("ascii"),
            build_projected_skills_root(version.id),
        )

    def _build_managed_custom_tools_payload(
        self,
        *,
        manifest: AgentManifest,
        source_archive_bytes: bytes | None,
    ):
        if not any(tool.execution_mode == "main" for tool in manifest.custom_tools):
            return ()
        if source_archive_bytes is None:
            raise RuntimeError(
                "Managed custom tools require the version to pin a source snapshot."
            )
        return build_managed_custom_tools(
            source_archive_bytes=source_archive_bytes,
            manifest=manifest,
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

    async def _prepare_message_parts(
        self,
        session: AsyncSession,
        *,
        parts: list[dict],
        principal_id: str,
    ) -> list[dict]:
        prepared_parts: list[dict] = []
        for part in parts:
            prepared_part = deepcopy(part)
            if not isinstance(prepared_part, dict):
                raise RuntimeError("Managed session message parts must be objects.")
            if prepared_part.get("type") not in {"file", "image"}:
                prepared_parts.append(prepared_part)
                continue
            prepared_parts.append(
                await self._prepare_attachment_part(
                    session,
                    part=prepared_part,
                    principal_id=principal_id,
                )
            )
        return prepared_parts

    async def _prepare_attachment_part(
        self,
        session: AsyncSession,
        *,
        part: dict,
        principal_id: str,
    ) -> dict:
        file_id = part.get("file_id")
        if not isinstance(file_id, str) or not file_id.strip():
            raise RuntimeError("Managed session attachment parts must include file_id.")

        lookup = await lookup_file_for_principal(
            session,
            file_id=file_id,
            principal_id=principal_id,
        )
        if lookup.record is None:
            raise RuntimeError(
                f"Managed session attachment {file_id!r} is missing or inaccessible."
            )

        file_record = lookup.record
        bucket = file_record.bucket
        if bucket is None or not bucket.strip():
            raise RuntimeError(
                f"Uploaded file {file_record.id!r} is missing storage bucket metadata."
            )

        workspace_path = _build_attachment_workspace_path(file_record)
        prepared_part = {
            **part,
            "file_id": file_record.id,
            "filename": file_record.filename,
            "content_type": file_record.content_type,
            "size_bytes": file_record.size_bytes,
            "bucket": bucket,
            "storage_key": file_record.storage_key,
            "workspace_path": str(workspace_path),
        }
        if part.get("type") != "image":
            return prepared_part

        mime_type = _normalize_image_content_type(file_record.content_type)
        if mime_type is None:
            mime_type = await self._sniff_image_content_type(
                bucket=bucket,
                object_key=file_record.storage_key,
            )
        if mime_type is None:
            raise RuntimeError(
                "Managed PI runtime image attachments require one of "
                + ", ".join(sorted(_SUPPORTED_IMAGE_CONTENT_TYPES))
                + f"; got {file_record.content_type!r} for file {file_record.id!r}."
            )
        prepared_part["content_type"] = mime_type
        prepared_part["mimeType"] = mime_type
        return prepared_part

    async def _sniff_image_content_type(
        self,
        *,
        bucket: str,
        object_key: str,
    ) -> str | None:
        prefix = bytearray()
        async for chunk in self._object_store.read_object_chunks(
            bucket=bucket,
            object_key=object_key,
            chunk_size=64,
        ):
            prefix.extend(chunk)
            if len(prefix) >= 64:
                break
        return _infer_image_content_type(bytes(prefix))


def _extract_llm_config_json(manifest_json: object) -> dict | None:
    if not isinstance(manifest_json, dict):
        return None
    llm_config = manifest_json.get("llm")
    if not isinstance(llm_config, dict):
        return None
    return deepcopy(llm_config)


def _build_attachment_workspace_path(file_record: File) -> PurePosixPath:
    return (
        _SESSION_UPLOADS_ROOT
        / file_record.id
        / normalize_uploaded_filename(file_record.filename)
    )


def _normalize_image_content_type(content_type: str | None) -> str | None:
    if content_type is None:
        return None
    normalized = content_type.split(";", maxsplit=1)[0].strip().lower()
    if normalized in _SUPPORTED_IMAGE_CONTENT_TYPES:
        return normalized
    return None


def _infer_image_content_type(payload_prefix: bytes) -> str | None:
    if payload_prefix.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if payload_prefix.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if payload_prefix.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if (
        len(payload_prefix) >= 12
        and payload_prefix.startswith(b"RIFF")
        and payload_prefix[8:12] == b"WEBP"
    ):
        return "image/webp"
    return None
