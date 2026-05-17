from __future__ import annotations

from datetime import UTC, datetime
import hashlib

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from agent_host.application import (
    SourceSnapshotAccessError,
    SourceSnapshotNotFoundError,
    SourceSnapshotService,
)
from agent_host.application.source_snapshots import build_create_source_snapshot_request
from agent_host.contracts import CreateSourceSnapshotRequest
from agent_host.db import SourceSnapshot, metadata
from agent_host.domain import ArchiveFormat, SourceSnapshotOrigin, SourceSnapshotStatus, StorageProvider
from agent_host.execution import InMemorySourceSnapshotObjectStore


async def build_session() -> tuple[AsyncSession, AsyncEngine]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", poolclass=StaticPool)
    async with engine.begin() as connection:
        await connection.run_sync(metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    return session_factory(), engine


def _request(payload: bytes, *, size_bytes: int | None = None) -> CreateSourceSnapshotRequest:
    return CreateSourceSnapshotRequest(
        archive_sha256=hashlib.sha256(payload).hexdigest(),
        size_bytes=len(payload) if size_bytes is None else size_bytes,
        archive_format=ArchiveFormat.TAR_GZ,
        origin=SourceSnapshotOrigin.LOCAL_CLI,
    )


@pytest.mark.asyncio
async def test_source_snapshot_finalize_idempotent_and_failure_paths() -> None:
    session, engine = await build_session()
    object_store = InMemorySourceSnapshotObjectStore()
    service = SourceSnapshotService(bucket="source-bucket", object_store=object_store)
    try:
        ready = await service.ingest_source_snapshot(
            session,
            _request(b"archive"),
            archive_bytes=b"archive",
            principal_id="org_123",
        )
        assert ready.status is SourceSnapshotStatus.READY
        assert (
            await service.finalize_source_snapshot(
                session,
                ready.source_snapshot_id,
                principal_id="org_123",
            )
        ).status is SourceSnapshotStatus.READY

        reserved = await service.create_source_snapshot(
            session,
            _request(b"missing"),
            principal_id="org_123",
        )
        missing = await service.finalize_source_snapshot(
            session,
            reserved.source_snapshot_id,
            principal_id="org_123",
        )
        assert missing.status is SourceSnapshotStatus.FAILED
        assert "not found" in (missing.failure_reason or "")
        assert (
            await service.finalize_source_snapshot(
                session,
                reserved.source_snapshot_id,
                principal_id="org_123",
            )
        ).status is SourceSnapshotStatus.FAILED

        size_mismatch = await service.create_source_snapshot(
            session,
            _request(b"actual", size_bytes=99),
            principal_id="org_123",
        )
        await object_store.write_object(
            bucket=size_mismatch.bucket,
            object_key=size_mismatch.object_key,
            content_type="application/gzip",
            payload=b"actual",
        )
        failed = await service.finalize_source_snapshot(
            session,
            size_mismatch.source_snapshot_id,
            principal_id="org_123",
        )
        assert failed.status is SourceSnapshotStatus.FAILED
        assert "size" in (failed.failure_reason or "")
    finally:
        await session.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_source_snapshot_lookup_and_validation_edges() -> None:
    session, engine = await build_session()
    object_store = InMemorySourceSnapshotObjectStore()
    service = SourceSnapshotService(bucket="source-bucket", object_store=object_store)
    try:
        session.add(
            SourceSnapshot(
                id="src_other",
                organization_id="org_other",
                status=SourceSnapshotStatus.READY,
                storage_provider=StorageProvider.GCS,
                bucket="source-bucket",
                object_key="source-snapshots/src_other/source.tar.gz",
                archive_format=ArchiveFormat.TAR_GZ,
                size_bytes=1,
                archive_sha256="a" * 64,
                origin=SourceSnapshotOrigin.LOCAL_CLI,
                uploaded_at=datetime.now(tz=UTC),
                verified_at=datetime.now(tz=UTC),
            )
        )
        await session.commit()

        with pytest.raises(SourceSnapshotNotFoundError):
            await service.get_source_snapshot(
                session,
                "src_missing",
                principal_id="org_123",
            )
        with pytest.raises(SourceSnapshotAccessError):
            await service.get_source_snapshot(
                session,
                "src_other",
                principal_id="org_123",
            )

        for request in (
            CreateSourceSnapshotRequest(archive_sha256="bad", size_bytes=1),
            CreateSourceSnapshotRequest(archive_sha256="a" * 64, size_bytes=0),
            CreateSourceSnapshotRequest(
                archive_sha256="a" * 64,
                size_bytes=1,
                metadata="not-a-dict",  # type: ignore[arg-type]
            ),
        ):
            with pytest.raises(ValueError):
                service._validate_create_request(request)

        normalized = build_create_source_snapshot_request(
            archive_sha256="A" * 64,
            size_bytes=1,
            metadata={"origin": "ci"},
        )
        assert normalized.archive_sha256 == "a" * 64
        assert normalized.origin is SourceSnapshotOrigin.CI
    finally:
        await session.close()
        await engine.dispose()
