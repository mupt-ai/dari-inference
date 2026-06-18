"""Integrity checks for stored source snapshot archives."""

from __future__ import annotations

from typing import TYPE_CHECKING

from agent_host.execution import SourceSnapshotObjectStore
from pathlib import Path

from agent_host.execution.storage.object_integrity import (
    ObjectIntegrityError,
    ObjectIntegrityReason,
    ObjectIntegritySpec,
    copy_verified_object_to_path,
    read_verified_object_bytes,
    verify_object_integrity,
)

if TYPE_CHECKING:
    from agent_host.db import SourceSnapshot


class SourceSnapshotIntegrityError(ValueError):
    """Raised when a stored source snapshot no longer matches its DB record."""


async def read_verified_source_snapshot_archive(
    object_store: SourceSnapshotObjectStore,
    snapshot: SourceSnapshot,
    *,
    max_size_bytes: int,
    object_key: str | None = None,
) -> bytes:
    """Read a snapshot object only after validating size and sha256."""
    try:
        return await read_verified_object_bytes(
            object_store,
            _source_snapshot_integrity_spec(
                snapshot,
                max_size_bytes=max_size_bytes,
                object_key=object_key,
            ),
        )
    except FileNotFoundError as exc:
        raise FileNotFoundError(
            "Uploaded archive not found in object storage."
        ) from exc
    except ObjectIntegrityError as exc:
        raise SourceSnapshotIntegrityError(
            _source_snapshot_failure_message(exc)
        ) from exc


async def copy_verified_source_snapshot_archive_to_path(
    object_store: SourceSnapshotObjectStore,
    snapshot: SourceSnapshot,
    destination_path: Path,
    *,
    max_size_bytes: int,
    object_key: str | None = None,
) -> None:
    """Copy a verified snapshot archive to disk without retaining bytes."""
    try:
        await copy_verified_object_to_path(
            object_store,
            _source_snapshot_integrity_spec(
                snapshot,
                max_size_bytes=max_size_bytes,
                object_key=object_key,
            ),
            destination_path,
        )
    except FileNotFoundError as exc:
        raise FileNotFoundError(
            "Uploaded archive not found in object storage."
        ) from exc
    except ObjectIntegrityError as exc:
        raise SourceSnapshotIntegrityError(
            _source_snapshot_failure_message(exc)
        ) from exc


async def verify_source_snapshot_object(
    object_store: SourceSnapshotObjectStore,
    snapshot: SourceSnapshot,
    *,
    max_size_bytes: int,
    object_key: str | None = None,
) -> None:
    """Validate snapshot object size and sha256 without retaining bytes."""
    try:
        await verify_object_integrity(
            object_store,
            _source_snapshot_integrity_spec(
                snapshot,
                max_size_bytes=max_size_bytes,
                object_key=object_key,
            ),
        )
    except FileNotFoundError as exc:
        raise FileNotFoundError(
            "Uploaded archive not found in object storage."
        ) from exc
    except ObjectIntegrityError as exc:
        raise SourceSnapshotIntegrityError(
            _source_snapshot_failure_message(exc)
        ) from exc


def _source_snapshot_integrity_spec(
    snapshot: SourceSnapshot,
    *,
    max_size_bytes: int,
    object_key: str | None,
) -> ObjectIntegritySpec:
    return ObjectIntegritySpec(
        bucket=snapshot.bucket,
        object_key=object_key or snapshot.object_key,
        expected_sha256=snapshot.archive_sha256,
        expected_size_bytes=snapshot.size_bytes,
        max_size_bytes=max_size_bytes,
    )


def _source_snapshot_failure_message(error: ObjectIntegrityError) -> str:
    if error.reason is ObjectIntegrityReason.MAX_SIZE_EXCEEDED:
        return "Uploaded archive exceeds the maximum source snapshot size."
    if error.reason is ObjectIntegrityReason.SIZE_MISMATCH:
        return "Uploaded archive size did not match the reserved snapshot size."
    if error.reason is ObjectIntegrityReason.CHECKSUM_MISMATCH:
        return "Uploaded archive checksum did not match."
    return "Uploaded archive failed integrity verification."
