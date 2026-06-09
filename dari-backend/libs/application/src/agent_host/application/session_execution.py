"""Application service for durable session workflow execution steps."""

from __future__ import annotations

from copy import deepcopy
from datetime import UTC, datetime
import logging
from pathlib import PurePosixPath

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agent_host.contracts import (
    DEFAULT_LLM_BASE_URL,
    ROUTER_LLM_MODEL,
    ROUTER_LLM_PROVIDER,
    ROUTER_ORGANIZATION_HEADER,
    AgentManifest,
    ManifestLlm,
    ManifestRetryPolicy,
    read_model_backend,
    ClaimedQueuedMessage,
    MessageResponse,
    RuntimeCustomServerConfig,
    RuntimeStateRef,
    PreparedSessionExecution,
    SessionTurnEvent,
    SessionTurnResult,
)
from agent_host.contracts.harnesses import get_harness_definition
from agent_host.contracts.managed_llm import is_managed_native_llm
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
from agent_host.domain import MessageStatus, normalize_uploaded_filename
from agent_host.execution import (
    ObjectStore,
    build_managed_skills,
    build_runtime_custom_tool_registrations,
)

from .errors import ManifestValidationError, SessionNotFoundError
from .messages import MessageEventSpec
from .messages import MessageProcessingResult, MessageService

logger = logging.getLogger(__name__)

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
        routing_base_url: str | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._message_service = message_service
        self._object_store = object_store
        self._routing_base_url = _normalize_routing_base_url(routing_base_url)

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
                raise SessionNotFoundError(f"Unknown session {session_id!r}.")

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
            try:
                manifest = AgentManifest.from_stored_object(version.manifest_json)
            except ValueError as exc:
                raise ManifestValidationError(str(exc)) from exc
            harness_kind, harness_protocol, custom_server = _manifest_harness_details(
                manifest
            )
            built_in_tool_names = tuple(
                dict.fromkeys(tool.name for tool in manifest.built_in_tools)
            )
            runtime_state = await session.get(SessionRuntimeState, session_id)

            state_ref: RuntimeStateRef | None = None
            if runtime_state is not None:
                if runtime_state.harness_kind != harness_kind:
                    raise RuntimeError(
                        f"Session {session_id!r} uses runtime state for harness "
                        f"{runtime_state.harness_kind!r}, but version {version.id!r} "
                        f"uses harness {harness_kind!r}."
                    )
                if (
                    runtime_state.state_object_key is not None
                    or runtime_state.state_json is not None
                ):
                    state_ref = RuntimeStateRef(
                        bucket=runtime_state.state_bucket,
                        object_key=runtime_state.state_object_key,
                        schema_version=runtime_state.state_schema_version,
                        state_json=deepcopy(runtime_state.state_json),
                    )
            source_archive_bytes = await self._read_source_bundle_bytes(
                session=session,
                version=version,
                manifest=manifest,
            )
            managed_skills = self._build_managed_skills_payload(
                manifest=manifest,
                source_archive_bytes=source_archive_bytes,
            )
            custom_tool_registrations = build_runtime_custom_tool_registrations(
                manifest=manifest,
                source_archive_bytes=source_archive_bytes,
            )
            return PreparedSessionExecution(
                session_id=session_id,
                message_id=message_id,
                attempt=message.attempt,
                version_id=version.id,
                harness_kind=harness_kind,
                harness_protocol=harness_protocol,
                custom_server=custom_server,
                built_in_tool_names=built_in_tool_names,
                message_parts=prepared_message_parts,
                version_runtime_metadata_json=deepcopy(version.runtime_metadata_json),
                llm_config_json=_extract_llm_config_json(
                    version.manifest_json,
                    session_record.llm_id,
                    runtime_metadata=version.runtime_metadata_json,
                    organization_id=session_record.organization_id,
                    routing_base_url=self._routing_base_url,
                ),
                session_sandbox_id=(
                    None if session_sandbox is None else session_sandbox.id
                ),
                state_ref=state_ref,
                managed_skills=managed_skills,
                host_custom_tools=custom_tool_registrations.host_custom_tools,
                external_custom_tools=custom_tool_registrations.external_custom_tools,
                organization_id=session_record.organization_id,
                created_by_user_id=session_record.created_by_user_id,
            )

    async def _read_source_bundle_bytes(
        self,
        *,
        session: AsyncSession,
        version: Version,
        manifest: AgentManifest,
    ) -> bytes | None:
        if not _runtime_requires_source_snapshot(manifest):
            return None
        if version.source_snapshot_id is None:
            raise RuntimeError(
                "Bundle-backed runtime resources require the version to pin a source snapshot."
            )
        source_snapshot = await session.get(SourceSnapshot, version.source_snapshot_id)
        if source_snapshot is None:
            raise RuntimeError(
                f"Version {version.id!r} references missing source snapshot {version.source_snapshot_id!r}."
            )
        if not _runtime_bootstrap_needs_source_archive_bytes(manifest):
            return None

        archive_bytes = bytearray()
        async for chunk in self._object_store.read_object_chunks(
            bucket=source_snapshot.bucket,
            object_key=version.source_bundle_key,
        ):
            archive_bytes.extend(chunk)
        return bytes(archive_bytes)

    def _build_managed_skills_payload(
        self,
        *,
        manifest: AgentManifest,
        source_archive_bytes: bytes | None,
    ):
        if not manifest.skills:
            return ()
        if source_archive_bytes is None:
            raise RuntimeError(
                "Managed skills require the version to pin a source snapshot."
            )
        return build_managed_skills(
            source_archive_bytes=source_archive_bytes,
            manifest=manifest,
        )

    async def persist_external_tool_request(
        self,
        *,
        session_id: str,
        message_id: str,
        events: tuple[SessionTurnEvent, ...],
    ) -> None:
        """Persist an external tool wait boundary and mark the message waiting."""
        async with self._session_factory() as session:
            session_record = await session.get(Session, session_id)
            if session_record is None:
                raise RuntimeError(f"Unknown session {session_id!r}.")
            message = await session.get(Message, message_id)
            if message is None or message.session_id != session_id:
                raise RuntimeError(
                    f"Unknown message {message_id!r} for session {session_id!r}."
                )
            message.status = MessageStatus.WAITING_FOR_TOOL.value
            if session_record.last_message_id == message.id:
                session_record.last_message_status = (
                    MessageStatus.WAITING_FOR_TOOL.value
                )
            await session.flush()
            await self._message_service.append_processing_events(
                session,
                session_id=session_id,
                message_id=message_id,
                events=(
                    *(
                        MessageEventSpec(
                            event_type=event.event_type,
                            data=deepcopy(event.data),
                        )
                        for event in events
                    ),
                    MessageEventSpec(
                        event_type="message.status_changed",
                        data={
                            "message_id": message_id,
                            "from": MessageStatus.RUNNING.value,
                            "to": MessageStatus.WAITING_FOR_TOOL.value,
                            "attempt": message.attempt,
                        },
                    ),
                ),
                commit=False,
            )
            await session.commit()

    async def persist_runtime_events(
        self,
        *,
        session_id: str,
        message_id: str,
        events: tuple[SessionTurnEvent, ...],
    ) -> None:
        """Persist Pi events without changing the stored workflow snapshot."""
        if not events:
            return
        async with self._session_factory() as session:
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

    async def persist_runtime_progress(
        self,
        *,
        session_id: str,
        message_id: str,
        state_ref: RuntimeStateRef | None,
        events: tuple[SessionTurnEvent, ...] = (),
    ) -> None:
        """Persist the current runtime state ref plus any emitted events."""
        async with self._session_factory() as session:
            session_record = await session.get(
                Session,
                session_id,
                with_for_update=True,
            )
            if session_record is None:
                raise SessionNotFoundError(f"Unknown session {session_id!r}.")
            harness_kind = await _load_session_harness_kind(
                session,
                session_record=session_record,
            )

            if state_ref is None:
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
                return

            runtime_state = await session.get(
                SessionRuntimeState,
                session_id,
                with_for_update=True,
            )
            if runtime_state is None:
                runtime_state = SessionRuntimeState(
                    session_id=session_id,
                    harness_kind=harness_kind,
                    state_bucket=state_ref.bucket,
                    state_object_key=state_ref.object_key,
                    state_schema_version=state_ref.schema_version,
                    state_json=deepcopy(state_ref.state_json),
                    updated_at=datetime.now(tz=UTC),
                )
                session.add(runtime_state)
            elif runtime_state.harness_kind != harness_kind:
                raise RuntimeError(
                    f"Session {session_id!r} uses unsupported runtime {runtime_state.harness_kind!r}."
                )
            else:
                if (
                    runtime_state.state_bucket == state_ref.bucket
                    and runtime_state.state_object_key == state_ref.object_key
                    and runtime_state.state_schema_version == state_ref.schema_version
                    and runtime_state.state_json == state_ref.state_json
                ):
                    if not events:
                        return
                else:
                    runtime_state.state_bucket = state_ref.bucket
                    runtime_state.state_object_key = state_ref.object_key
                    runtime_state.state_schema_version = state_ref.schema_version
                    runtime_state.state_json = deepcopy(state_ref.state_json)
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
            response = await self._message_service.complete_processed_message(
                session,
                session_id=session_id,
                message_id=message_id,
                result=processing_result,
            )
        if result.status == "failed":
            try:
                await self._rollback_runtime_state(
                    session_id=session_id,
                    state_ref=result.rollback_state_ref,
                )
            except Exception:
                logger.exception(
                    "runtime_state_rollback_failed",
                    extra={"session_id": session_id, "message_id": message_id},
                )
        return response

    async def _rollback_runtime_state(
        self,
        *,
        session_id: str,
        state_ref: RuntimeStateRef | None,
    ) -> None:
        """Restore the runtime to the pre-turn state after a failed turn.

        Failed turns can leave the latest state at an intermediate boundary
        (for example, waiting for an LLM result). Rolling back preserves the
        existing conversation while excluding the failed user turn. If the turn
        had no pre-existing state, clear the runtime ref.
        """
        async with self._session_factory() as session:
            runtime_state = await session.get(
                SessionRuntimeState,
                session_id,
                with_for_update=True,
            )
            if state_ref is None:
                if runtime_state is None:
                    return
                if (
                    runtime_state.state_object_key is None
                    and runtime_state.state_json is None
                ):
                    return
                runtime_state.state_bucket = None
                runtime_state.state_object_key = None
                runtime_state.state_schema_version = 1
                runtime_state.state_json = None
                runtime_state.updated_at = datetime.now(tz=UTC)
                await session.commit()
                return

            now = datetime.now(tz=UTC)
            if runtime_state is None:
                session_record = await session.get(Session, session_id)
                if session_record is None:
                    raise SessionNotFoundError(f"Unknown session {session_id!r}.")
                harness_kind = await _load_session_harness_kind(
                    session,
                    session_record=session_record,
                )
                session.add(
                    SessionRuntimeState(
                        session_id=session_id,
                        harness_kind=harness_kind,
                        state_bucket=state_ref.bucket,
                        state_object_key=state_ref.object_key,
                        state_schema_version=state_ref.schema_version,
                        state_json=deepcopy(state_ref.state_json),
                        updated_at=now,
                    )
                )
                await session.commit()
                return
            runtime_state.state_bucket = state_ref.bucket
            runtime_state.state_object_key = state_ref.object_key
            runtime_state.state_schema_version = state_ref.schema_version
            runtime_state.state_json = deepcopy(state_ref.state_json)
            runtime_state.updated_at = now
            await session.commit()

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
                "Managed runtime image attachments require one of "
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


def _runtime_requires_source_snapshot(manifest: AgentManifest) -> bool:
    if manifest.skills or manifest.extensions:
        return True
    return any(
        tool.execution_mode == "main"
        or tool.input_schema is not None
        or tool.output_schema is not None
        for tool in manifest.custom_tools
    )


def _runtime_bootstrap_needs_source_archive_bytes(manifest: AgentManifest) -> bool:
    if manifest.skills:
        return True
    return any(
        tool.input_schema is not None or tool.output_schema is not None
        for tool in manifest.custom_tools
    )


def _extract_llm_config_json(
    manifest_json: object,
    llm_id: str | None = None,
    *,
    runtime_metadata: dict | None = None,
    organization_id: str | None = None,
    routing_base_url: str | None = None,
) -> dict | None:
    try:
        manifest = AgentManifest.from_stored_object(manifest_json)
        llm = manifest.llm
    except ValueError:
        llm_config = (
            manifest_json.get("llm") if isinstance(manifest_json, dict) else None
        )
        try:
            llm = ManifestLlm.from_object(llm_config)
        except ValueError:
            return None
    try:
        backend = read_model_backend(runtime_metadata)
    except ValueError as exc:
        raise ManifestValidationError(str(exc)) from exc

    if llm is None:
        if backend.kind != "router":
            return None
        effective = {"retry_policy": ManifestRetryPolicy.default().to_dict()}
    else:
        llm_option = llm.resolve_option(llm_id)
        effective = llm_option.to_dict()
        if "base_url" not in effective and not is_managed_native_llm(
            llm_option.provider,
            llm_option.model,
        ):
            effective["base_url"] = DEFAULT_LLM_BASE_URL
        if "retry_policy" not in effective:
            effective["retry_policy"] = ManifestRetryPolicy.default().to_dict()

    if backend.kind == "router":
        if backend.router_id is None:
            raise ManifestValidationError("Router model backends require router_id.")
        normalized_routing_base_url = _normalize_routing_base_url(routing_base_url)
        if normalized_routing_base_url is None:
            raise ManifestValidationError(
                "DARI_ROUTING_URL is required for router-backed agents."
            )
        if organization_id is None:
            raise ManifestValidationError(
                "organization_id is required for router-backed agents."
            )
        effective.update(
            {
                "provider": ROUTER_LLM_PROVIDER,
                "model": ROUTER_LLM_MODEL,
                "base_url": f"{normalized_routing_base_url}/{backend.router_id}",
                "headers": {ROUTER_ORGANIZATION_HEADER: organization_id},
            }
        )
        effective.pop("api_key_secret", None)
    return effective


def _normalize_routing_base_url(value: str | None) -> str | None:
    if value is None:
        return None
    normalized = value.strip().rstrip("/")
    return normalized or None


def _manifest_harness_details(
    manifest: AgentManifest,
) -> tuple[str, str, RuntimeCustomServerConfig | None]:
    if manifest.harness is None:
        raise ManifestValidationError("Manifest harness block is required.")
    if get_harness_definition(manifest.harness.kind) is None:
        raise ManifestValidationError(
            f"Manifest harness.kind {manifest.harness.kind!r} is not supported."
        )
    custom_server = manifest.harness.custom_runtime_server
    return (
        manifest.harness.kind,
        manifest.harness.protocol,
        None if custom_server is None else custom_server.to_runtime_config(),
    )


async def _load_session_harness_kind(
    session: AsyncSession,
    *,
    session_record: Session,
) -> str:
    version = await session.get(Version, session_record.version_id)
    if version is None:
        raise RuntimeError(
            f"Session {session_record.id!r} is pinned to a missing version."
        )
    try:
        manifest = AgentManifest.from_stored_object(version.manifest_json)
    except ValueError as exc:
        raise ManifestValidationError(str(exc)) from exc
    harness_kind, _, _ = _manifest_harness_details(manifest)
    return harness_kind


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
