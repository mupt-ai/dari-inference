"""Application services for source snapshot upload flows."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.contracts import (
    CreateSourceSnapshotRequest,
    CreateSourceSnapshotResponse,
    FinalizeSourceSnapshotResponse,
)
from agent_host.db import (
    SourceSnapshot,
    get_referencing_version_id_for_source_snapshot,
    lookup_source_snapshot_for_principal,
)
from agent_host.domain import (
    DEFAULT_MAX_SOURCE_SNAPSHOT_ARCHIVE_SIZE_BYTES,
    ArchiveFormat,
    SourceSnapshotStatus,
    StorageProvider,
    build_source_snapshot_object_key,
    generate_prefixed_id,
)
from agent_host.execution import SourceSnapshotObjectStore

from agent_host.contracts.helpers.datetimes import normalize_utc
from .bundle_inspection import load_bundle_details_from_archive_path
from .errors import (
    SourceSnapshotAccessError,
    SourceSnapshotInUseError,
    SourceSnapshotNotFoundError,
    SourceSnapshotNotReadyError,
)
from .source_snapshot_integrity import (
    SourceSnapshotIntegrityError,
    copy_verified_source_snapshot_archive_to_path,
    verify_source_snapshot_object,
)
from .source_snapshot_metadata import normalize_source_snapshot_metadata

CHECKSUM_RE = re.compile(r"^[0-9a-f]{64}$")
ARCHIVE_CONTENT_TYPE = "application/gzip"


def build_create_source_snapshot_request(
    *,
    archive_sha256: str,
    size_bytes: int,
    metadata: dict[str, Any] | None,
) -> CreateSourceSnapshotRequest:
    """Build a validated create request from CLI-provided metadata."""
    normalized_metadata = normalize_source_snapshot_metadata(metadata)

    return CreateSourceSnapshotRequest(
        archive_sha256=archive_sha256.lower(),
        size_bytes=size_bytes,
        archive_format=ArchiveFormat.TAR_GZ,
        origin=normalized_metadata.origin,
        audit_metadata=normalized_metadata.audit_metadata,
        metadata=normalized_metadata.metadata,
    )


class SourceSnapshotService:
    """Own the source snapshot reserve/upload/finalize lifecycle."""

    def __init__(
        self,
        *,
        bucket: str,
        object_store: SourceSnapshotObjectStore,
        max_archive_size_bytes: int = DEFAULT_MAX_SOURCE_SNAPSHOT_ARCHIVE_SIZE_BYTES,
    ) -> None:
        if max_archive_size_bytes <= 0:
            raise ValueError("max_archive_size_bytes must be positive.")
        self._bucket = bucket
        self._object_store = object_store
        self._max_archive_size_bytes = max_archive_size_bytes

    async def create_source_snapshot(
        self,
        session: AsyncSession,
        request: CreateSourceSnapshotRequest,
        *,
        principal_id: str,
        api_key_id: str | None = None,
    ) -> CreateSourceSnapshotResponse:
        """Reserve storage for a future source snapshot upload."""
        self._validate_create_request(request)
        snapshot = await self._reserve_snapshot(
            session,
            request,
            principal_id=principal_id,
            api_key_id=api_key_id,
        )

        signed_upload = await self._object_store.create_signed_upload(
            bucket=snapshot.bucket,
            object_key=snapshot.object_key,
            content_type=ARCHIVE_CONTENT_TYPE,
            size_bytes=snapshot.size_bytes,
        )
        await session.commit()

        return CreateSourceSnapshotResponse(
            source_snapshot_id=snapshot.id,
            bucket=snapshot.bucket,
            object_key=snapshot.object_key,
            upload_url=signed_upload.upload_url,
            upload_headers=dict(signed_upload.upload_headers),
            expires_at=signed_upload.expires_at,
            status=snapshot.status,
        )

    async def ingest_source_snapshot(
        self,
        session: AsyncSession,
        request: CreateSourceSnapshotRequest,
        *,
        archive_bytes: bytes,
        principal_id: str,
        api_key_id: str | None = None,
    ) -> FinalizeSourceSnapshotResponse:
        """Persist inline archive bytes and mark the snapshot ready."""
        self._validate_create_request(request)
        if len(archive_bytes) != request.size_bytes:
            raise ValueError(
                "archive_bytes length must match the declared source snapshot size."
            )
        snapshot = await self._reserve_snapshot(
            session,
            request,
            principal_id=principal_id,
            api_key_id=api_key_id,
        )
        await session.commit()
        await self._object_store.write_object(
            bucket=snapshot.bucket,
            object_key=snapshot.object_key,
            content_type=ARCHIVE_CONTENT_TYPE,
            payload=archive_bytes,
        )
        return await self.finalize_source_snapshot(
            session,
            snapshot.id,
            principal_id=principal_id,
        )

    async def finalize_source_snapshot(
        self,
        session: AsyncSession,
        source_snapshot_id: str,
        *,
        principal_id: str,
    ) -> FinalizeSourceSnapshotResponse:
        """Verify the uploaded object and mark the snapshot ready or failed."""
        snapshot = await self.get_source_snapshot(
            session,
            source_snapshot_id,
            principal_id=principal_id,
        )
        if snapshot.status is SourceSnapshotStatus.FAILED:
            return FinalizeSourceSnapshotResponse(
                source_snapshot_id=snapshot.id,
                status=snapshot.status,
                failure_reason=snapshot.failure_reason,
            )

        try:
            await verify_source_snapshot_object(
                self._object_store,
                snapshot,
                max_size_bytes=self._max_archive_size_bytes,
            )
        except (FileNotFoundError, SourceSnapshotIntegrityError) as exc:
            snapshot.status = SourceSnapshotStatus.FAILED
            snapshot.failure_reason = str(exc)
            await session.commit()
            return FinalizeSourceSnapshotResponse(
                source_snapshot_id=snapshot.id,
                status=snapshot.status,
                failure_reason=snapshot.failure_reason,
            )

        if snapshot.status is not SourceSnapshotStatus.READY:
            now = datetime.now(timezone.utc)
            snapshot.status = SourceSnapshotStatus.READY
            snapshot.failure_reason = None
            snapshot.uploaded_at = snapshot.uploaded_at or now
            snapshot.verified_at = now
            await session.commit()

        return FinalizeSourceSnapshotResponse(
            source_snapshot_id=snapshot.id, status=snapshot.status
        )

    async def load_snapshot_manifest(
        self,
        session: AsyncSession,
        source_snapshot_id: str,
        *,
        principal_id: str,
    ) -> tuple[dict[str, Any], str | None]:
        """Parse the uploaded bundle and return its public manifest shape."""
        snapshot = await self.get_source_snapshot(
            session,
            source_snapshot_id,
            principal_id=principal_id,
        )
        if snapshot.status is not SourceSnapshotStatus.READY:
            raise SourceSnapshotNotReadyError(
                f"Snapshot {source_snapshot_id!r} is not ready for inspection."
            )

        try:
            with TemporaryDirectory(prefix="agent-host-source-snapshot-") as temp_dir:
                archive_path = Path(temp_dir) / "source.tar.gz"
                await copy_verified_source_snapshot_archive_to_path(
                    self._object_store,
                    snapshot,
                    archive_path,
                    max_size_bytes=self._max_archive_size_bytes,
                )
                bundle = load_bundle_details_from_archive_path(archive_path)
        except (FileNotFoundError, SourceSnapshotIntegrityError) as exc:
            raise SourceSnapshotNotReadyError(
                f"Snapshot {source_snapshot_id!r} failed integrity verification."
            ) from exc
        system_prompt = None
        if bundle.manifest.harness is None or bundle.manifest.harness.kind != "flue":
            system_prompt = bundle.system_prompt
        return bundle.manifest.to_public_dict(), system_prompt

    async def delete_source_snapshot(
        self,
        session: AsyncSession,
        source_snapshot_id: str,
        *,
        principal_id: str,
    ) -> None:
        """Delete an unreferenced snapshot and its stored object."""
        snapshot = await self.get_source_snapshot(
            session,
            source_snapshot_id,
            principal_id=principal_id,
        )

        referenced_version_id = await get_referencing_version_id_for_source_snapshot(
            session,
            source_snapshot_id=snapshot.id,
        )
        if referenced_version_id is not None:
            raise SourceSnapshotInUseError(
                f"Source snapshot {source_snapshot_id!r} is already referenced by "
                f"version {referenced_version_id!r}."
            )

        lease_expires_at = normalize_utc(snapshot.publish_lease_expires_at)
        if lease_expires_at is not None and lease_expires_at > datetime.now(
            tz=timezone.utc
        ):
            raise SourceSnapshotInUseError(
                f"Source snapshot {source_snapshot_id!r} is currently being "
                "published; retry after the publish completes."
            )

        await self._object_store.delete_object(
            bucket=snapshot.bucket,
            object_key=snapshot.object_key,
        )
        await session.delete(snapshot)
        await session.commit()

    async def get_source_snapshot(
        self,
        session: AsyncSession,
        source_snapshot_id: str,
        *,
        principal_id: str,
    ) -> SourceSnapshot:
        """Load a snapshot and enforce principal ownership."""
        lookup = await lookup_source_snapshot_for_principal(
            session,
            source_snapshot_id=source_snapshot_id,
            principal_id=principal_id,
        )
        if lookup.record is None and not lookup.exists:
            raise SourceSnapshotNotFoundError(
                f"Unknown source snapshot {source_snapshot_id!r}."
            )
        if lookup.record is None:
            raise SourceSnapshotAccessError(
                f"Organization {principal_id!r} cannot access snapshot "
                f"{source_snapshot_id!r}."
            )
        return lookup.record

    def _validate_create_request(self, request: CreateSourceSnapshotRequest) -> None:
        if not CHECKSUM_RE.match(request.archive_sha256.lower()):
            raise ValueError(
                "archive_sha256 must be a lowercase 64-character hex digest."
            )
        if request.size_bytes <= 0:
            raise ValueError("size_bytes must be a positive integer.")
        if request.size_bytes > self._max_archive_size_bytes:
            raise ValueError(
                "size_bytes exceeds the maximum source snapshot archive size of "
                f"{self._max_archive_size_bytes} bytes."
            )
        if request.metadata is not None and not isinstance(request.metadata, dict):
            raise ValueError("metadata must be a JSON-like object when provided.")

    async def _reserve_snapshot(
        self,
        session: AsyncSession,
        request: CreateSourceSnapshotRequest,
        *,
        principal_id: str,
        api_key_id: str | None = None,
    ) -> SourceSnapshot:
        source_snapshot_id = generate_prefixed_id("src")
        snapshot = SourceSnapshot(
            id=source_snapshot_id,
            organization_id=principal_id,
            status=SourceSnapshotStatus.PENDING_UPLOAD,
            storage_provider=StorageProvider.GCS,
            bucket=self._bucket,
            object_key=build_source_snapshot_object_key(
                source_snapshot_id, request.archive_sha256
            ),
            archive_format=request.archive_format,
            size_bytes=request.size_bytes,
            archive_sha256=request.archive_sha256.lower(),
            origin=request.origin,
            git_commit_sha=request.audit_metadata.git_commit_sha,
            git_ref=request.audit_metadata.git_ref,
            git_dirty=request.audit_metadata.git_dirty,
            ci_provider=request.audit_metadata.ci_provider,
            ci_run_id=request.audit_metadata.ci_run_id,
            ci_run_url=request.audit_metadata.ci_run_url,
            metadata_json=request.metadata,
            created_by_api_key_id=api_key_id,
        )
        session.add(snapshot)
        await session.flush()
        return snapshot
