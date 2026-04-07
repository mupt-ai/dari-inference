"""Application services for source snapshot upload flows."""

from __future__ import annotations

from typing import Any
from datetime import datetime, timezone
import hashlib
import re

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.contracts import (
    CreateSourceSnapshotRequest,
    CreateSourceSnapshotResponse,
    FinalizeSourceSnapshotResponse,
)
from agent_host.db import SourceSnapshot, Version
from agent_host.domain import (
    ArchiveFormat,
    SourceSnapshotAuditMetadata,
    SourceSnapshotOrigin,
    SourceSnapshotStatus,
    StorageProvider,
    build_source_snapshot_object_key,
    generate_prefixed_id,
)
from agent_host.execution import SourceSnapshotObjectStore

from .errors import (
    SourceSnapshotAccessError,
    SourceSnapshotInUseError,
    SourceSnapshotNotFoundError,
)

CHECKSUM_RE = re.compile(r"^[0-9a-f]{64}$")
ARCHIVE_CONTENT_TYPE = "application/gzip"


def build_create_source_snapshot_request(
    *,
    archive_sha256: str,
    size_bytes: int,
    metadata: dict[str, Any] | None,
) -> CreateSourceSnapshotRequest:
    """Build a validated create request from CLI-provided metadata."""
    resolved_metadata = dict(metadata or {})
    ci_run_id = _optional_string(
        resolved_metadata.get("github_run_id")
    ) or _optional_string(resolved_metadata.get("ci_run_id"))
    ci_provider = _optional_string(resolved_metadata.get("ci_provider"))
    if ci_provider is None and ci_run_id is not None:
        ci_provider = "github_actions"

    raw_origin = _optional_string(resolved_metadata.get("origin"))
    if raw_origin == SourceSnapshotOrigin.CI.value:
        origin = SourceSnapshotOrigin.CI
    elif raw_origin == SourceSnapshotOrigin.LOCAL_CLI.value:
        origin = SourceSnapshotOrigin.LOCAL_CLI
    elif any(
        (
            ci_run_id,
            ci_provider,
            _optional_string(resolved_metadata.get("ci_run_url")),
        )
    ):
        origin = SourceSnapshotOrigin.CI
    else:
        origin = SourceSnapshotOrigin.LOCAL_CLI

    return CreateSourceSnapshotRequest(
        archive_sha256=archive_sha256.lower(),
        size_bytes=size_bytes,
        archive_format=ArchiveFormat.TAR_GZ,
        origin=origin,
        audit_metadata=SourceSnapshotAuditMetadata(
            git_commit_sha=_optional_string(resolved_metadata.get("git_commit_sha"))
            or _optional_string(resolved_metadata.get("commit_sha")),
            git_ref=_optional_string(resolved_metadata.get("git_ref")),
            git_dirty=_optional_bool(resolved_metadata.get("git_dirty")),
            ci_provider=ci_provider,
            ci_run_id=ci_run_id,
            ci_run_url=_optional_string(resolved_metadata.get("ci_run_url")),
        ),
        metadata=resolved_metadata or None,
    )


def _optional_string(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    stripped = value.strip()
    return stripped or None


def _optional_bool(value: object) -> bool | None:
    if isinstance(value, bool):
        return value
    return None


class SourceSnapshotService:
    """Own the source snapshot reserve/upload/finalize lifecycle."""

    def __init__(
        self,
        *,
        bucket: str,
        object_store: SourceSnapshotObjectStore,
    ) -> None:
        self._bucket = bucket
        self._object_store = object_store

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
        snapshot = await session.get(SourceSnapshot, source_snapshot_id)
        if snapshot is None:
            raise SourceSnapshotNotFoundError(
                f"Unknown source snapshot {source_snapshot_id!r}."
            )
        if snapshot.organization_id != principal_id:
            raise SourceSnapshotAccessError(
                f"Organization {principal_id!r} cannot access snapshot "
                f"{source_snapshot_id!r}."
            )
        if snapshot.status is SourceSnapshotStatus.READY:
            return FinalizeSourceSnapshotResponse(
                source_snapshot_id=snapshot.id, status=snapshot.status
            )
        if snapshot.status is SourceSnapshotStatus.FAILED:
            return FinalizeSourceSnapshotResponse(
                source_snapshot_id=snapshot.id,
                status=snapshot.status,
                failure_reason=snapshot.failure_reason,
            )

        object_metadata = await self._object_store.get_object_metadata(
            bucket=snapshot.bucket, object_key=snapshot.object_key
        )
        if object_metadata is None:
            snapshot.status = SourceSnapshotStatus.FAILED
            snapshot.failure_reason = "Uploaded archive not found in object storage."
            await session.commit()
            return FinalizeSourceSnapshotResponse(
                source_snapshot_id=snapshot.id,
                status=snapshot.status,
                failure_reason=snapshot.failure_reason,
            )
        if object_metadata.size_bytes != snapshot.size_bytes:
            snapshot.status = SourceSnapshotStatus.FAILED
            snapshot.failure_reason = (
                "Uploaded archive size did not match the reserved snapshot size."
            )
            await session.commit()
            return FinalizeSourceSnapshotResponse(
                source_snapshot_id=snapshot.id,
                status=snapshot.status,
                failure_reason=snapshot.failure_reason,
            )

        hasher = hashlib.sha256()
        async for chunk in self._object_store.read_object_chunks(
            bucket=snapshot.bucket, object_key=snapshot.object_key
        ):
            hasher.update(chunk)

        digest = hasher.hexdigest()
        if digest != snapshot.archive_sha256:
            snapshot.status = SourceSnapshotStatus.FAILED
            snapshot.failure_reason = "Uploaded archive checksum did not match."
            await session.commit()
            return FinalizeSourceSnapshotResponse(
                source_snapshot_id=snapshot.id,
                status=snapshot.status,
                failure_reason=snapshot.failure_reason,
            )

        now = datetime.now(timezone.utc)
        snapshot.status = SourceSnapshotStatus.READY
        snapshot.failure_reason = None
        snapshot.uploaded_at = snapshot.uploaded_at or now
        snapshot.verified_at = now
        await session.commit()

        return FinalizeSourceSnapshotResponse(
            source_snapshot_id=snapshot.id, status=snapshot.status
        )

    async def delete_expired_unreferenced_snapshots(
        self, session: AsyncSession, *, older_than: datetime
    ) -> list[str]:
        """Delete unreferenced pending or failed snapshots older than a cutoff."""
        statement = (
            select(SourceSnapshot)
            .outerjoin(
                Version,
                Version.source_snapshot_id == SourceSnapshot.id,
            )
            .where(
                SourceSnapshot.status.in_(
                    [
                        SourceSnapshotStatus.PENDING_UPLOAD,
                        SourceSnapshotStatus.FAILED,
                    ]
                ),
                SourceSnapshot.created_at < older_than,
                Version.id.is_(None),
            )
        )
        result = await session.execute(statement)
        expired_snapshots = list(result.scalars())
        deleted_ids: list[str] = []
        for snapshot in expired_snapshots:
            await self._object_store.delete_object(
                bucket=snapshot.bucket, object_key=snapshot.object_key
            )
            deleted_ids.append(snapshot.id)
            await session.delete(snapshot)

        await session.commit()
        return deleted_ids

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

        referenced_version_id = await session.scalar(
            select(Version.id).where(Version.source_snapshot_id == snapshot.id).limit(1)
        )
        if referenced_version_id is not None:
            raise SourceSnapshotInUseError(
                f"Source snapshot {source_snapshot_id!r} is already referenced by "
                f"version {referenced_version_id!r}."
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
        statement = select(SourceSnapshot).where(
            SourceSnapshot.id == source_snapshot_id
        )
        result = await session.execute(statement)
        snapshot = result.scalar_one_or_none()
        if snapshot is None:
            raise SourceSnapshotNotFoundError(
                f"Unknown source snapshot {source_snapshot_id!r}."
            )
        if snapshot.organization_id != principal_id:
            raise SourceSnapshotAccessError(
                f"Organization {principal_id!r} cannot access snapshot "
                f"{source_snapshot_id!r}."
            )
        return snapshot

    @staticmethod
    def _validate_create_request(request: CreateSourceSnapshotRequest) -> None:
        if not CHECKSUM_RE.match(request.archive_sha256.lower()):
            raise ValueError(
                "archive_sha256 must be a lowercase 64-character hex digest."
            )
        if request.size_bytes <= 0:
            raise ValueError("size_bytes must be a positive integer.")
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
