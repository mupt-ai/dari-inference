"""Provider-neutral session-owned sandbox lifecycle helpers."""

from __future__ import annotations

from contextlib import suppress
import json
import shlex
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import PurePosixPath
from typing import Any, Protocol

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agent_host.contracts import (
    AgentManifest,
    PiToolExecutionContext,
    PreparedSessionExecution,
)
from agent_host.db import (
    Session,
    SessionSandbox,
    StorageBinding,
    SourceSnapshot,
    Version,
)
from agent_host.domain import (
    ExecutionBackendProvider,
    SessionSandboxStatus,
    StorageBindingProvider,
    build_storage_binding_session_prefix,
    generate_prefixed_id,
)

from ..cost_tracking import CostAttribution, CostTracker
from ..managed_keys import ManagedCredentialResolver
from ..source_bundle_paths import build_managed_source_bundle_root
from ..organization_credentials import OrganizationCredentialResolver
from ..runtime.prepared import extract_manifest_sandbox_prepared_runtime_metadata
from ..storage.object_store import ObjectStore
from .runtime import LocalRuntimeSandboxProvider, RuntimeSandbox

_SESSION_BUNDLE_ARCHIVE = PurePosixPath(".dari") / "source-bundle.tar.gz"
_CUSTOMER_WORKSPACE_PATH = PurePosixPath("customer")
_GCSFUSE_CREDENTIALS_ROOT = PurePosixPath("/tmp/dari-gcsfuse")


@dataclass(frozen=True, slots=True)
class ResolvedSandboxCredentials:
    """Runtime-only manifest-sandbox credentials resolved from an OrganizationCredential."""

    provider: ExecutionBackendProvider
    api_key: str
    managed: bool = False


@dataclass(frozen=True, slots=True)
class PreparedRuntimeDescriptor:
    """Manifest-backed prepared-runtime descriptor for sandbox provisioning."""

    provider: ExecutionBackendProvider
    template_id: str


@dataclass(frozen=True, slots=True)
class SessionSandboxAcquireResult:
    """Active sandbox plus session-owned durable handle metadata."""

    session_sandbox_id: str
    sandbox: RuntimeSandbox
    provisioned: bool


@dataclass(frozen=True, slots=True)
class SessionSandboxProvisionRequest:
    """Inputs required to provision one provider-native session sandbox."""

    session_id: str
    message_id: str
    attempt: int
    runtime_environment: dict[str, str]
    credentials: ResolvedSandboxCredentials
    prepared_runtime: PreparedRuntimeDescriptor | None
    timeout_seconds: int
    metadata: dict[str, str]


class SessionSandboxBackend(Protocol):
    """Provision and reconnect provider-native session sandboxes."""

    async def provision_sandbox(
        self,
        request: SessionSandboxProvisionRequest,
    ) -> RuntimeSandbox:
        """Provision one new runtime sandbox."""
        ...

    async def connect_sandbox(
        self,
        *,
        credentials: ResolvedSandboxCredentials,
        provider_handle_json: dict[str, Any],
        timeout_seconds: int,
    ) -> RuntimeSandbox:
        """Reconnect one existing provider sandbox handle."""
        ...

    def build_provider_handle(self, sandbox: RuntimeSandbox) -> dict[str, Any]:
        """Return the provider-native reconnect handle to persist."""
        ...


class LocalSessionSandboxBackend:
    """Local tempdir-backed backend used in tests."""

    def __init__(self) -> None:
        self._provider = LocalRuntimeSandboxProvider()

    async def provision_sandbox(
        self,
        request: SessionSandboxProvisionRequest,
    ) -> RuntimeSandbox:
        return await self._provider.create_sandbox(
            session_id=request.session_id,
            message_id=request.message_id,
            attempt=request.attempt,
            envs=request.runtime_environment,
            metadata=request.metadata,
            timeout_seconds=request.timeout_seconds,
        )

    async def connect_sandbox(
        self,
        *,
        credentials: ResolvedSandboxCredentials,
        provider_handle_json: dict[str, Any],
        timeout_seconds: int,
    ) -> RuntimeSandbox:
        del credentials
        sandbox_id = _require_provider_handle_sandbox_id(provider_handle_json)
        return await self._provider.connect_sandbox(
            sandbox_id=sandbox_id,
            timeout_seconds=timeout_seconds,
        )

    def build_provider_handle(self, sandbox: RuntimeSandbox) -> dict[str, Any]:
        return {
            "sandbox_id": sandbox.sandbox_id,
            "backend_name": sandbox.backend_name,
        }


class SessionSandboxBackendRegistry:
    """Resolve the provider-specific backend for one execution provider."""

    def __init__(self, backends: dict[ExecutionBackendProvider, SessionSandboxBackend]):
        self._backends = dict(backends)

    def get_backend(
        self,
        provider: ExecutionBackendProvider,
    ) -> SessionSandboxBackend:
        backend = self._backends.get(provider)
        if backend is None:
            raise RuntimeError(
                f"Session sandbox provider {provider.value!r} is not supported yet."
            )
        return backend


class SessionSandboxManager:
    """Own one session's durable sandbox lifecycle and provider handle state."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        object_store: ObjectStore,
        source_snapshot_bucket: str,
        credential_resolver: (
            ManagedCredentialResolver | OrganizationCredentialResolver
        ),
        backend_registry: SessionSandboxBackendRegistry,
        sandbox_timeout_seconds: int = 1800,
        cost_tracker: CostTracker | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._object_store = object_store
        self._source_snapshot_bucket = source_snapshot_bucket
        self._credential_resolver = credential_resolver
        self._backend_registry = backend_registry
        self._sandbox_timeout_seconds = sandbox_timeout_seconds
        self._cost_tracker = cost_tracker

    async def acquire_for_tool_execution(
        self,
        tool_context: PiToolExecutionContext,
        *,
        runtime_environment: dict[str, str],
    ) -> SessionSandboxAcquireResult:
        context = await self._load_prepare_context(
            tool_context=tool_context,
            session_sandbox_id=tool_context.session_sandbox_id,
        )
        if context.provider_handle_json is not None:
            connected = await self._try_connect_provider_handle(
                credentials=context.credentials,
                provider_handle_json=context.provider_handle_json,
            )
            if connected is not None:
                try:
                    await self._mount_storage_binding(
                        sandbox=connected,
                        organization_id=context.organization_id,
                        session_id=tool_context.session_id,
                        storage_binding=context.storage_binding,
                    )
                except Exception:
                    with suppress(Exception):
                        await connected.close()
                else:
                    persisted_session_sandbox_id = await self._persist_active_handle(
                        session_sandbox_id=(
                            None
                            if context.session_sandbox is None
                            else context.session_sandbox.id
                        ),
                        session_id=tool_context.session_id,
                        version_id=context.version.id,
                        provider=context.credentials.provider,
                        provider_handle_json=context.provider_handle_json,
                        metadata_json=_build_session_sandbox_metadata(
                            source_bundle_bucket=context.source_bundle_bucket,
                            source_bundle_key=context.version.source_bundle_key,
                            source_bundle_sha256=context.source_bundle_sha256,
                        ),
                        provisioned_now=False,
                        credentials=context.credentials,
                        manifest_json=context.version.manifest_json,
                    )
                    return SessionSandboxAcquireResult(
                        session_sandbox_id=persisted_session_sandbox_id,
                        sandbox=connected,
                        provisioned=False,
                    )

        sandbox = await self._provision_new_sandbox(
            session_id=tool_context.session_id,
            message_id=tool_context.message_id,
            attempt=tool_context.attempt,
            version=context.version,
            source_bundle_bucket=context.source_bundle_bucket,
            credentials=context.credentials,
            prepared_runtime=context.prepared_runtime,
            runtime_environment=runtime_environment,
        )
        try:
            await self._mount_storage_binding(
                sandbox=sandbox,
                organization_id=context.organization_id,
                session_id=tool_context.session_id,
                storage_binding=context.storage_binding,
            )
        except Exception:
            await sandbox.close()
            raise
        session_sandbox_id = await self._persist_active_handle(
            session_sandbox_id=(
                context.session_sandbox.id
                if context.session_sandbox is not None
                else None
            ),
            session_id=tool_context.session_id,
            version_id=context.version.id,
            provider=context.credentials.provider,
            provider_handle_json=self._backend_registry.get_backend(
                context.credentials.provider
            ).build_provider_handle(sandbox),
            metadata_json=_build_session_sandbox_metadata(
                source_bundle_bucket=context.source_bundle_bucket,
                source_bundle_key=context.version.source_bundle_key,
                source_bundle_sha256=context.source_bundle_sha256,
            ),
            provisioned_now=True,
            credentials=context.credentials,
            manifest_json=context.version.manifest_json,
        )
        return SessionSandboxAcquireResult(
            session_sandbox_id=session_sandbox_id,
            sandbox=sandbox,
            provisioned=True,
        )

    async def acquire_for_prepared_execution(
        self,
        prepared: PreparedSessionExecution,
        *,
        runtime_environment: dict[str, str],
    ) -> SessionSandboxAcquireResult:
        """Acquire one session sandbox and materialize prepared attachments."""
        acquisition = await self.acquire_for_tool_execution(
            prepared.as_tool_execution_context(),
            runtime_environment=runtime_environment,
        )
        await self._materialize_prepared_message_attachments(
            sandbox=acquisition.sandbox,
            message_parts=prepared.message_parts,
        )
        return acquisition

    async def acquire_existing_session_sandbox(
        self,
        *,
        session_sandbox_id: str,
        session_id: str,
        message_id: str,
        attempt: int,
        runtime_environment: dict[str, str],
    ) -> SessionSandboxAcquireResult:
        context = await self._load_existing_context(session_sandbox_id)

        if context.provider_handle_json is not None:
            connected = await self._try_connect_provider_handle(
                credentials=context.credentials,
                provider_handle_json=context.provider_handle_json,
            )
            if connected is not None:
                try:
                    await self._mount_storage_binding(
                        sandbox=connected,
                        organization_id=context.organization_id,
                        session_id=session_id,
                        storage_binding=context.storage_binding,
                    )
                except Exception:
                    with suppress(Exception):
                        await connected.close()
                else:
                    persisted_session_sandbox_id = await self._persist_active_handle(
                        session_sandbox_id=session_sandbox_id,
                        session_id=session_id,
                        version_id=context.version.id,
                        provider=context.credentials.provider,
                        provider_handle_json=context.provider_handle_json,
                        metadata_json=_build_session_sandbox_metadata(
                            source_bundle_bucket=context.source_bundle_bucket,
                            source_bundle_key=context.version.source_bundle_key,
                            source_bundle_sha256=context.source_bundle_sha256,
                        ),
                        provisioned_now=False,
                        credentials=context.credentials,
                        manifest_json=context.version.manifest_json,
                    )
                    return SessionSandboxAcquireResult(
                        session_sandbox_id=persisted_session_sandbox_id,
                        sandbox=connected,
                        provisioned=False,
                    )

        sandbox = await self._provision_new_sandbox(
            session_id=session_id,
            message_id=message_id,
            attempt=attempt,
            version=context.version,
            source_bundle_bucket=context.source_bundle_bucket,
            credentials=context.credentials,
            prepared_runtime=context.prepared_runtime,
            runtime_environment=runtime_environment,
        )
        try:
            await self._mount_storage_binding(
                sandbox=sandbox,
                organization_id=context.organization_id,
                session_id=session_id,
                storage_binding=context.storage_binding,
            )
        except Exception:
            await sandbox.close()
            raise
        persisted_session_sandbox_id = await self._persist_active_handle(
            session_sandbox_id=context.session_sandbox.id
            if context.session_sandbox
            else None,
            session_id=session_id,
            version_id=context.version.id,
            provider=context.credentials.provider,
            provider_handle_json=self._backend_registry.get_backend(
                context.credentials.provider
            ).build_provider_handle(sandbox),
            metadata_json=_build_session_sandbox_metadata(
                source_bundle_bucket=context.source_bundle_bucket,
                source_bundle_key=context.version.source_bundle_key,
                source_bundle_sha256=context.source_bundle_sha256,
            ),
            provisioned_now=True,
            credentials=context.credentials,
            manifest_json=context.version.manifest_json,
        )
        return SessionSandboxAcquireResult(
            session_sandbox_id=persisted_session_sandbox_id,
            sandbox=sandbox,
            provisioned=True,
        )

    async def suspend_session_sandbox(self, session_sandbox_id: str) -> None:
        context = await self._load_existing_context(session_sandbox_id)
        if context.provider_handle_json is None:
            await self._update_session_sandbox_status(
                session_sandbox_id,
                status=SessionSandboxStatus.STOPPED,
                provider_handle_json=None,
            )
            await self._record_sandbox_runtime_cost(
                context=context,
                ended_at=datetime.now(tz=UTC),
            )
            return

        sandbox = None
        try:
            sandbox = await self._try_connect_existing(context)
            if sandbox is None:
                await self._update_session_sandbox_status(
                    session_sandbox_id,
                    status=SessionSandboxStatus.ERROR,
                    provider_handle_json=context.provider_handle_json,
                )
                return
            await sandbox.pause()
            await self._update_session_sandbox_status(
                session_sandbox_id,
                status=SessionSandboxStatus.STOPPED,
                provider_handle_json=self._backend_registry.get_backend(
                    context.credentials.provider
                ).build_provider_handle(sandbox),
            )
            await self._record_sandbox_runtime_cost(
                context=context,
                ended_at=datetime.now(tz=UTC),
            )
        finally:
            del sandbox

    async def terminate_session_sandbox(self, session_sandbox_id: str) -> None:
        context = await self._load_existing_context(session_sandbox_id)
        if context.provider_handle_json is not None:
            sandbox = await self._try_connect_existing(context)
            if sandbox is not None:
                await sandbox.close()
        await self._mark_session_sandbox_closed(session_sandbox_id)
        await self._record_sandbox_runtime_cost(
            context=context,
            ended_at=datetime.now(tz=UTC),
        )

    async def _provision_new_sandbox(
        self,
        *,
        session_id: str,
        message_id: str,
        attempt: int,
        version: Version,
        source_bundle_bucket: str,
        credentials: ResolvedSandboxCredentials,
        prepared_runtime: PreparedRuntimeDescriptor | None,
        runtime_environment: dict[str, str],
    ) -> RuntimeSandbox:
        backend = self._backend_registry.get_backend(credentials.provider)
        sandbox = await backend.provision_sandbox(
            SessionSandboxProvisionRequest(
                session_id=session_id,
                message_id=message_id,
                attempt=attempt,
                runtime_environment=runtime_environment,
                credentials=credentials,
                prepared_runtime=prepared_runtime,
                timeout_seconds=self._sandbox_timeout_seconds,
                metadata={"version_id": version.id},
            )
        )
        try:
            # Local sandboxes never start from a provider-prepared image, so they
            # still need the pinned source bundle materialized even when publish
            # stored manifest prepared-runtime metadata. This legacy path targets
            # sandbox.bundle_root and should not be treated as the canonical
            # main custom-tool source root for prepared runtimes.
            if prepared_runtime is None or isinstance(
                backend, LocalSessionSandboxBackend
            ):
                await self._materialize_source_bundle(
                    sandbox=sandbox,
                    source_bundle_bucket=source_bundle_bucket,
                    source_bundle_key=version.source_bundle_key,
                )
            # Managed bundle-backed resources always get an Agent Host-owned
            # pinned source copy under the workspace-managed source-bundle root
            # so tool and skill access does not depend on image-specific
            # /bundle layout.
            if _needs_managed_source_bundle(version):
                await self._materialize_source_bundle(
                    sandbox=sandbox,
                    source_bundle_bucket=source_bundle_bucket,
                    source_bundle_key=version.source_bundle_key,
                    target_root=build_managed_source_bundle_root(
                        sandbox.workspace_root
                    ),
                )
        except Exception:
            await sandbox.close()
            raise
        return sandbox

    async def _materialize_source_bundle(
        self,
        *,
        sandbox: RuntimeSandbox,
        source_bundle_bucket: str,
        source_bundle_key: str,
        target_root: str | None = None,
    ) -> None:
        archive_bytes = await self._read_object_bytes(
            bucket=source_bundle_bucket,
            object_key=source_bundle_key,
        )
        destination_root = target_root or sandbox.bundle_root
        archive_path = _sandbox_path(sandbox.workspace_root, _SESSION_BUNDLE_ARCHIVE)
        await sandbox.make_dir(
            _sandbox_path(sandbox.workspace_root, PurePosixPath(".dari"))
        )
        await sandbox.make_dir(destination_root)
        await sandbox.write_file(archive_path, archive_bytes)
        extraction = await sandbox.run_command(
            command=(
                "sh",
                "-c",
                "mkdir -p "
                + shlex.quote(destination_root)
                + " && tar -xzf "
                + shlex.quote(archive_path)
                + " -C "
                + shlex.quote(destination_root)
                + " && rm -f "
                + shlex.quote(archive_path),
            ),
            envs={},
            timeout_seconds=self._sandbox_timeout_seconds,
        )
        if extraction.exit_code == 0 and extraction.error is None:
            return
        stderr_text = extraction.stderr.strip()
        raise RuntimeError(
            "Failed to materialize the source bundle inside the session sandbox."
            + (f" stderr: {stderr_text}" if stderr_text else "")
            + (f" error: {extraction.error}" if extraction.error else "")
        )

    async def _materialize_prepared_message_attachments(
        self,
        *,
        sandbox: RuntimeSandbox,
        message_parts: list[dict[str, Any]],
    ) -> None:
        for part in message_parts:
            if not isinstance(part, dict):
                raise RuntimeError("Prepared session message parts must be objects.")
            if part.get("type") not in {"file", "image"}:
                continue
            bucket = _require_non_empty_string(part.get("bucket"), "bucket")
            storage_key = _require_non_empty_string(
                part.get("storage_key"), "storage_key"
            )
            workspace_path = _require_relative_workspace_path(
                part.get("workspace_path")
            )
            await sandbox.write_file(
                _sandbox_path(sandbox.workspace_root, workspace_path),
                await self._read_object_bytes(bucket=bucket, object_key=storage_key),
            )

    async def _read_object_bytes(self, *, bucket: str, object_key: str) -> bytes:
        chunks: list[bytes] = []
        async for chunk in self._object_store.read_object_chunks(
            bucket=bucket,
            object_key=object_key,
        ):
            chunks.append(chunk)
        return b"".join(chunks)

    async def _try_connect_existing(
        self,
        context: "_LoadedSessionSandboxContext",
    ) -> RuntimeSandbox | None:
        if context.provider_handle_json is None:
            return None
        return await self._try_connect_provider_handle(
            credentials=context.credentials,
            provider_handle_json=context.provider_handle_json,
        )

    async def _try_connect_provider_handle(
        self,
        *,
        credentials: ResolvedSandboxCredentials,
        provider_handle_json: dict[str, Any],
    ) -> RuntimeSandbox | None:
        backend = self._backend_registry.get_backend(credentials.provider)
        try:
            return await backend.connect_sandbox(
                credentials=credentials,
                provider_handle_json=provider_handle_json,
                timeout_seconds=self._sandbox_timeout_seconds,
            )
        except Exception:
            return None

    async def _mount_storage_binding(
        self,
        *,
        sandbox: RuntimeSandbox,
        organization_id: str,
        session_id: str,
        storage_binding: StorageBinding | None,
    ) -> None:
        if storage_binding is None:
            return
        if storage_binding.provider != StorageBindingProvider.GCS:
            raise RuntimeError(
                f"Storage binding provider {storage_binding.provider.value!r} is not supported yet."
            )

        credential = await self._credential_resolver.resolve_one(
            organization_id,
            storage_binding.service_account_key_credential_name,
        )
        try:
            parsed_key = json.loads(credential.value)
        except json.JSONDecodeError as exc:
            raise RuntimeError(
                "Storage binding service account key credential did not contain valid JSON."
            ) from exc
        if not isinstance(parsed_key, dict):
            raise RuntimeError(
                "Storage binding service account key credential did not contain a JSON object."
            )

        key_directory = str(_GCSFUSE_CREDENTIALS_ROOT / storage_binding.id)
        key_path = str(_GCSFUSE_CREDENTIALS_ROOT / storage_binding.id / "key.json")
        mount_target = _sandbox_path(sandbox.workspace_root, _CUSTOMER_WORKSPACE_PATH)
        only_dir = build_storage_binding_session_prefix(
            base_prefix=storage_binding.base_prefix,
            session_id=session_id,
        )

        await sandbox.make_dir(key_directory)
        await sandbox.make_dir(mount_target)
        await sandbox.write_file(
            key_path,
            json.dumps(parsed_key, separators=(",", ":"), sort_keys=True),
        )
        mount_result = None
        try:
            mount_result = await sandbox.run_command(
                command=(
                    "sh",
                    "-c",
                    _build_gcsfuse_mount_script(
                        bucket=storage_binding.bucket,
                        only_dir=only_dir,
                        key_directory=key_directory,
                        key_path=key_path,
                        mount_target=mount_target,
                    ),
                ),
                envs={},
                timeout_seconds=self._sandbox_timeout_seconds,
            )
        finally:
            with suppress(Exception):
                await sandbox.run_command(
                    command=("sh", "-c", "rm -f " + shlex.quote(key_path)),
                    envs={},
                    timeout_seconds=min(self._sandbox_timeout_seconds, 30),
                )

        if mount_result is None:
            raise RuntimeError(
                "Failed to mount customer workspace via gcsfuse for an unknown reason."
            )
        if mount_result.exit_code == 0 and mount_result.error is None:
            return

        stderr_text = mount_result.stderr.strip()
        stdout_text = mount_result.stdout.strip()
        raise RuntimeError(
            "Failed to mount customer workspace via gcsfuse."
            + (f" stderr: {stderr_text}" if stderr_text else "")
            + (f" stdout: {stdout_text}" if stdout_text else "")
            + (f" error: {mount_result.error}" if mount_result.error else "")
        )

    async def _load_prepare_context(
        self,
        *,
        tool_context: PiToolExecutionContext,
        session_sandbox_id: str | None,
    ) -> "_LoadedSessionSandboxContext":
        async with self._session_factory() as session:
            version = await session.get(Version, tool_context.version_id)
            if version is None:
                raise RuntimeError(f"Unknown version {tool_context.version_id!r}.")
            session_record = await session.get(Session, tool_context.session_id)
            if session_record is None:
                raise RuntimeError(f"Unknown session {tool_context.session_id!r}.")
            storage_binding = await _load_storage_binding(
                session,
                session_record.storage_binding_id,
            )

            session_sandbox = await self._load_session_sandbox_record(
                session,
                session_id=tool_context.session_id,
                session_sandbox_id=session_sandbox_id,
            )
            source_snapshot = await _load_source_snapshot(
                session, version.source_snapshot_id
            )
            credentials = await self._resolve_sandbox_credentials(
                manifest_json=version.manifest_json,
                organization_id=session_record.organization_id,
            )
            prepared_runtime = _load_manifest_prepared_runtime_descriptor(
                version.runtime_metadata_json
            )
            return _LoadedSessionSandboxContext(
                organization_id=session_record.organization_id,
                storage_binding=storage_binding,
                session_sandbox=session_sandbox,
                version=version,
                credentials=credentials,
                prepared_runtime=prepared_runtime,
                provider_handle_json=(
                    None
                    if session_sandbox is None
                    else session_sandbox.provider_handle_json
                ),
                source_bundle_sha256=(
                    None if source_snapshot is None else source_snapshot.archive_sha256
                ),
                source_bundle_bucket=(
                    self._source_snapshot_bucket
                    if source_snapshot is None
                    else source_snapshot.bucket
                ),
            )

    async def _load_existing_context(
        self,
        session_sandbox_id: str,
    ) -> "_LoadedSessionSandboxContext":
        async with self._session_factory() as session:
            session_sandbox = await session.get(SessionSandbox, session_sandbox_id)
            if session_sandbox is None:
                raise RuntimeError(f"Unknown session sandbox {session_sandbox_id!r}.")

            version = await session.get(Version, session_sandbox.version_id)
            if version is None:
                raise RuntimeError(
                    f"Session sandbox {session_sandbox_id!r} is pinned to a missing version."
                )
            session_record = await session.get(Session, session_sandbox.session_id)
            if session_record is None:
                raise RuntimeError(
                    f"Session sandbox {session_sandbox_id!r} belongs to a missing session."
                )
            storage_binding = await _load_storage_binding(
                session,
                session_record.storage_binding_id,
            )
            credentials = await self._resolve_sandbox_credentials(
                manifest_json=version.manifest_json,
                organization_id=session_record.organization_id,
            )
            prepared_runtime = _load_manifest_prepared_runtime_descriptor(
                version.runtime_metadata_json
            )
            source_snapshot = await _load_source_snapshot(
                session, version.source_snapshot_id
            )
            return _LoadedSessionSandboxContext(
                organization_id=session_record.organization_id,
                storage_binding=storage_binding,
                session_sandbox=session_sandbox,
                version=version,
                credentials=credentials,
                prepared_runtime=prepared_runtime,
                provider_handle_json=session_sandbox.provider_handle_json,
                source_bundle_sha256=(
                    None if source_snapshot is None else source_snapshot.archive_sha256
                ),
                source_bundle_bucket=(
                    self._source_snapshot_bucket
                    if source_snapshot is None
                    else source_snapshot.bucket
                ),
            )

    async def _resolve_sandbox_credentials(
        self,
        *,
        manifest_json: object,
        organization_id: str,
    ) -> ResolvedSandboxCredentials:
        manifest = AgentManifest.from_stored_object(manifest_json)
        if manifest.sandbox is None:
            raise RuntimeError(
                "Managed Pi runtime requires manifest.sandbox to be present."
            )
        if manifest.sandbox.provider is not ExecutionBackendProvider.E2B:
            raise RuntimeError(
                f"Manifest sandbox provider {manifest.sandbox.provider.value!r} is not supported yet."
            )
        credential = await self._credential_resolver.resolve_one(
            organization_id,
            manifest.sandbox.provider_api_key_secret,
        )
        return ResolvedSandboxCredentials(
            provider=manifest.sandbox.provider,
            api_key=credential.value,
            managed=getattr(credential, "managed", False) is True,
        )

    async def _load_session_sandbox_record(
        self,
        session: AsyncSession,
        *,
        session_id: str,
        session_sandbox_id: str | None,
    ) -> SessionSandbox | None:
        if session_sandbox_id is not None:
            record = await session.get(SessionSandbox, session_sandbox_id)
            if record is None:
                raise RuntimeError(f"Unknown session sandbox {session_sandbox_id!r}.")
            if record.session_id != session_id:
                raise RuntimeError(
                    f"Session sandbox {session_sandbox_id!r} does not belong to session {session_id!r}."
                )
            return record

        result = await session.execute(
            select(SessionSandbox).where(SessionSandbox.session_id == session_id)
        )
        return result.scalar_one_or_none()

    async def _persist_active_handle(
        self,
        *,
        session_sandbox_id: str | None,
        session_id: str | None = None,
        version_id: str,
        provider: ExecutionBackendProvider,
        provider_handle_json: dict[str, Any],
        metadata_json: dict[str, Any],
        provisioned_now: bool,
        credentials: ResolvedSandboxCredentials,
        manifest_json: object,
    ) -> str:
        cpu_count, memory_mb = _extract_sandbox_resources(manifest_json)
        async with self._session_factory() as session:
            if session_sandbox_id is not None:
                record = await session.get(
                    SessionSandbox, session_sandbox_id, with_for_update=True
                )
            elif session_id is not None:
                result = await session.execute(
                    select(SessionSandbox)
                    .where(SessionSandbox.session_id == session_id)
                    .with_for_update()
                )
                record = result.scalar_one_or_none()
            else:
                record = None

            now = datetime.now(tz=UTC)
            cost_metadata = _cost_tracking_metadata_from_existing(
                record.metadata_json if record is not None else None
            )
            provider_handle_sandbox_id = provider_handle_json.get("sandbox_id")
            if provisioned_now or not cost_metadata.get("started_at"):
                cost_metadata["started_at"] = now.isoformat()
            cost_metadata["managed"] = bool(credentials.managed)
            if cpu_count is not None:
                cost_metadata["cpu_count"] = cpu_count
            if memory_mb is not None:
                cost_metadata["memory_mb"] = memory_mb
            if isinstance(provider_handle_sandbox_id, str):
                cost_metadata["sandbox_id"] = provider_handle_sandbox_id
            merged_metadata = {**metadata_json, _COST_METADATA_KEY: cost_metadata}
            if record is None:
                if session_id is None:
                    raise RuntimeError(
                        "session_id is required when creating a session sandbox."
                    )
                record = SessionSandbox(
                    id=generate_prefixed_id("ssbx"),
                    session_id=session_id,
                    version_id=version_id,
                    provider=provider,
                    status=SessionSandboxStatus.ACTIVE,
                    provider_handle_json=provider_handle_json,
                    metadata_json=merged_metadata,
                    created_at=now,
                    updated_at=now,
                    closed_at=None,
                )
                session.add(record)
            else:
                record.version_id = version_id
                record.provider = provider
                record.status = SessionSandboxStatus.ACTIVE
                record.provider_handle_json = provider_handle_json
                record.metadata_json = merged_metadata
                record.updated_at = now
                record.closed_at = None

            await session.commit()
            return record.id

    async def _record_sandbox_runtime_cost(
        self,
        *,
        context: "_LoadedSessionSandboxContext",
        ended_at: datetime,
    ) -> None:
        """Record cost for the currently-open sandbox interval, then close it.

        A sandbox can suspend → resume multiple times before it's finally
        terminated. We bill per open interval: provision (or resume) opens an
        interval by stamping ``started_at`` into metadata; suspend / terminate
        closes it by recording a cost_event for ``[started_at, ended_at]`` and
        clearing ``started_at`` so the next resume starts a fresh interval.
        If ``started_at`` is already cleared (e.g. terminate after suspend),
        we skip — the interval was already billed.
        """
        if self._cost_tracker is None:
            return
        if context.session_sandbox is None:
            return
        cost_metadata = _cost_tracking_metadata_from_existing(
            context.session_sandbox.metadata_json
        )
        started_at_raw = cost_metadata.get("started_at")
        if not isinstance(started_at_raw, str):
            return
        try:
            started_at = datetime.fromisoformat(started_at_raw)
        except ValueError:
            return
        if started_at.tzinfo is None:
            started_at = started_at.replace(tzinfo=UTC)

        managed = bool(cost_metadata.get("managed", False))
        if not managed:
            # Only Dari-paid sandboxes land in cost_events today; user-billed
            # sandboxes can be recorded later if the dashboard needs them.
            await self._clear_cost_interval_start(context.session_sandbox.id)
            return

        cpu_count = _coerce_int(cost_metadata.get("cpu_count"))
        memory_mb = _coerce_int(cost_metadata.get("memory_mb"))
        sandbox_id = cost_metadata.get("sandbox_id")
        attribution = CostAttribution(
            organization_id=context.organization_id,
            agent_id=context.version.agent_id,
            version_id=context.version.id,
            session_id=context.session_sandbox.session_id,
        )
        await self._cost_tracker.record_e2b_sandbox_runtime(
            attribution=attribution,
            sandbox_id=sandbox_id if isinstance(sandbox_id, str) else None,
            cpu_count=cpu_count,
            memory_mb=memory_mb,
            started_at=started_at,
            ended_at=ended_at,
            managed=managed,
        )
        await self._clear_cost_interval_start(context.session_sandbox.id)

    async def _clear_cost_interval_start(self, session_sandbox_id: str) -> None:
        """Forget the open interval so the next resume re-opens it cleanly."""
        async with self._session_factory() as session:
            record = await session.get(
                SessionSandbox, session_sandbox_id, with_for_update=True
            )
            if record is None:
                return
            cost_metadata = _cost_tracking_metadata_from_existing(record.metadata_json)
            if "started_at" not in cost_metadata:
                return
            cost_metadata.pop("started_at", None)
            existing = dict(record.metadata_json or {})
            existing[_COST_METADATA_KEY] = cost_metadata
            record.metadata_json = existing
            record.updated_at = datetime.now(tz=UTC)
            await session.commit()

    async def _update_session_sandbox_status(
        self,
        session_sandbox_id: str,
        *,
        status: SessionSandboxStatus,
        provider_handle_json: dict[str, Any] | None,
    ) -> None:
        async with self._session_factory() as session:
            record = await session.get(
                SessionSandbox, session_sandbox_id, with_for_update=True
            )
            if record is None:
                return

            record.status = status
            record.provider_handle_json = provider_handle_json
            record.updated_at = datetime.now(tz=UTC)
            if status is SessionSandboxStatus.CLOSED:
                record.closed_at = record.updated_at
            await session.commit()

    async def _mark_session_sandbox_closed(self, session_sandbox_id: str) -> None:
        await self._update_session_sandbox_status(
            session_sandbox_id,
            status=SessionSandboxStatus.CLOSED,
            provider_handle_json=None,
        )


@dataclass(frozen=True, slots=True)
class _LoadedSessionSandboxContext:
    organization_id: str
    storage_binding: StorageBinding | None
    session_sandbox: SessionSandbox | None
    version: Version
    credentials: ResolvedSandboxCredentials
    prepared_runtime: PreparedRuntimeDescriptor | None
    provider_handle_json: dict[str, Any] | None
    source_bundle_sha256: str | None
    source_bundle_bucket: str


def _coerce_int(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    return None


def _require_provider_handle_sandbox_id(provider_handle_json: dict[str, Any]) -> str:
    sandbox_id = provider_handle_json.get("sandbox_id")
    if not isinstance(sandbox_id, str) or not sandbox_id.strip():
        raise RuntimeError(
            "Session sandbox provider handle did not contain sandbox_id."
        )
    return sandbox_id


def _build_session_sandbox_metadata(
    *,
    source_bundle_bucket: str,
    source_bundle_key: str,
    source_bundle_sha256: str | None,
) -> dict[str, Any]:
    metadata: dict[str, Any] = {
        "source_bundle_bucket": source_bundle_bucket,
        "source_bundle_key": source_bundle_key,
    }
    if source_bundle_sha256:
        metadata["source_bundle_sha256"] = source_bundle_sha256
    return metadata


_COST_METADATA_KEY = "cost_tracking"


def _cost_tracking_metadata_from_existing(
    existing: dict[str, Any] | None,
) -> dict[str, Any]:
    if existing is None:
        return {}
    payload = existing.get(_COST_METADATA_KEY)
    return dict(payload) if isinstance(payload, dict) else {}


def _extract_sandbox_resources(
    manifest_json: Any,
) -> tuple[int | None, int | None]:
    """Return (cpu_count, memory_mb) declared in the manifest, or (None, None)."""
    try:
        manifest = AgentManifest.from_stored_object(manifest_json)
    except ValueError:
        return (None, None)
    if manifest.sandbox is None or manifest.sandbox.resources is None:
        return (None, None)
    return (manifest.sandbox.resources.cpu, manifest.sandbox.resources.memory_mb)


async def _load_source_snapshot(
    session: AsyncSession,
    source_snapshot_id: str | None,
) -> SourceSnapshot | None:
    if source_snapshot_id is None:
        return None
    return await session.get(SourceSnapshot, source_snapshot_id)


async def _load_storage_binding(
    session: AsyncSession,
    storage_binding_id: str | None,
) -> StorageBinding | None:
    if storage_binding_id is None:
        return None
    record = await session.get(StorageBinding, storage_binding_id)
    if record is None:
        raise RuntimeError(f"Unknown storage binding {storage_binding_id!r}.")
    return record


def _sandbox_path(root: str, relative_path: PurePosixPath) -> str:
    return str(PurePosixPath(root).joinpath(relative_path))


def _build_gcsfuse_mount_script(
    *,
    bucket: str,
    only_dir: str,
    key_directory: str,
    key_path: str,
    mount_target: str,
) -> str:
    quoted_bucket = shlex.quote(bucket)
    quoted_only_dir = shlex.quote(only_dir)
    quoted_key_directory = shlex.quote(key_directory)
    quoted_key_path = shlex.quote(key_path)
    quoted_mount_target = shlex.quote(mount_target)
    return "\n".join(
        [
            "set -eu",
            f"KEY_DIRECTORY={quoted_key_directory}",
            f"KEY_FILE={quoted_key_path}",
            f"MOUNT_TARGET={quoted_mount_target}",
            'mkdir -p "$KEY_DIRECTORY" "$MOUNT_TARGET"',
            'chmod 700 "$KEY_DIRECTORY"',
            'chmod 755 "$MOUNT_TARGET"',
            'chmod 600 "$KEY_FILE"',
            "run_as_root() {",
            '  if [ "$(id -u)" -eq 0 ]; then',
            '    "$@"',
            "    return",
            "  fi",
            "  if command -v sudo >/dev/null 2>&1; then",
            '    sudo -n "$@"',
            "    return",
            "  fi",
            "  echo 'Mounting gcsfuse inside the sandbox requires root or passwordless sudo.' >&2",
            "  exit 127",
            "}",
            "if ! command -v gcsfuse >/dev/null 2>&1; then",
            "  echo 'gcsfuse is not installed in the sandbox image.' >&2",
            "  exit 127",
            "fi",
            'if grep -Fqs " $MOUNT_TARGET " /proc/mounts; then',
            "  if command -v fusermount >/dev/null 2>&1; then",
            '    run_as_root fusermount -u "$MOUNT_TARGET"',
            "  elif command -v fusermount3 >/dev/null 2>&1; then",
            '    run_as_root fusermount3 -u "$MOUNT_TARGET"',
            "  else",
            '    run_as_root umount "$MOUNT_TARGET"',
            "  fi",
            "fi",
            'uid="$(id -u)"',
            'gid="$(id -g)"',
            "run_as_root gcsfuse \\",
            "  --implicit-dirs \\",
            '  --key-file "$KEY_FILE" \\',
            '  --uid "$uid" \\',
            '  --gid "$gid" \\',
            "  -o allow_other \\",
            "  --file-mode 0777 \\",
            "  --dir-mode 0777 \\",
            f"  --only-dir {quoted_only_dir} \\",
            f"  {quoted_bucket} \\",
            '  "$MOUNT_TARGET"',
        ]
    )


def _require_non_empty_string(value: object, name: str) -> str:
    if isinstance(value, str) and value.strip():
        return value
    raise RuntimeError(f"Prepared session attachment field {name!r} is required.")


def _require_relative_workspace_path(value: object) -> PurePosixPath:
    if not isinstance(value, str) or not value.strip():
        raise RuntimeError(
            "Prepared session attachment field 'workspace_path' is required."
        )
    path = PurePosixPath(value)
    if path.is_absolute() or any(part in {"", ".."} for part in path.parts):
        raise RuntimeError(
            "Prepared session attachment workspace_path must stay within the workspace."
        )
    return path


def _load_manifest_prepared_runtime_descriptor(
    version_runtime_metadata_json: dict[str, Any] | None,
) -> PreparedRuntimeDescriptor | None:
    prepared_runtime = extract_manifest_sandbox_prepared_runtime_metadata(
        version_runtime_metadata_json
    )
    if prepared_runtime is None:
        return None
    return PreparedRuntimeDescriptor(
        provider=prepared_runtime.provider,
        template_id=prepared_runtime.template_id,
    )


def _needs_managed_source_bundle(version: Version) -> bool:
    manifest = AgentManifest.from_stored_object(version.manifest_json)
    return bool(manifest.skills) or any(
        tool.execution_mode == "main" for tool in manifest.custom_tools
    )
