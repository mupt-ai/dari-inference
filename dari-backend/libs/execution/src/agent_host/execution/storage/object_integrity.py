"""Reusable integrity checks for object-store blobs."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
import hashlib
from pathlib import Path

from .object_store import ObjectStore


class ObjectIntegrityReason(StrEnum):
    """Stable object integrity failure categories."""

    MAX_SIZE_EXCEEDED = "max_size_exceeded"
    SIZE_MISMATCH = "size_mismatch"
    CHECKSUM_MISMATCH = "checksum_mismatch"


class ObjectIntegrityError(ValueError):
    """Raised when a stored object does not match its expected integrity."""

    def __init__(self, reason: ObjectIntegrityReason) -> None:
        self.reason = reason
        super().__init__(reason.value)


@dataclass(frozen=True, slots=True)
class ObjectIntegritySpec:
    """Expected size/hash constraints for one object-store blob."""

    bucket: str
    object_key: str
    expected_sha256: str | None
    expected_size_bytes: int | None
    max_size_bytes: int


async def verify_object_integrity(
    object_store: ObjectStore,
    spec: ObjectIntegritySpec,
) -> None:
    """Validate object size and checksum without retaining bytes."""
    await _read_or_verify_object(object_store, spec, collect_bytes=False)


async def read_verified_object_bytes(
    object_store: ObjectStore,
    spec: ObjectIntegritySpec,
) -> bytes:
    """Read object bytes only after validating size and checksum."""
    return await _read_or_verify_object(object_store, spec, collect_bytes=True)


async def copy_verified_object_to_path(
    object_store: ObjectStore,
    spec: ObjectIntegritySpec,
    destination_path: Path,
) -> None:
    """Copy object bytes to disk while validating size and checksum."""
    await _read_or_verify_object(
        object_store,
        spec,
        collect_bytes=False,
        destination_path=destination_path,
    )


async def _read_or_verify_object(
    object_store: ObjectStore,
    spec: ObjectIntegritySpec,
    *,
    collect_bytes: bool,
    destination_path: Path | None = None,
) -> bytes:
    if spec.max_size_bytes <= 0:
        raise ValueError("max_size_bytes must be positive.")

    metadata = await object_store.get_object_metadata(
        bucket=spec.bucket,
        object_key=spec.object_key,
    )
    if metadata is None:
        raise FileNotFoundError(f"No object stored at {spec.bucket}/{spec.object_key}.")
    if metadata.size_bytes > spec.max_size_bytes:
        raise ObjectIntegrityError(ObjectIntegrityReason.MAX_SIZE_EXCEEDED)
    if (
        spec.expected_size_bytes is not None
        and metadata.size_bytes != spec.expected_size_bytes
    ):
        raise ObjectIntegrityError(ObjectIntegrityReason.SIZE_MISMATCH)

    if collect_bytes and destination_path is not None:
        raise ValueError("collect_bytes and destination_path are mutually exclusive.")

    hasher = hashlib.sha256() if spec.expected_sha256 is not None else None
    total_size = 0
    chunks: list[bytes] | None = [] if collect_bytes else None
    output_file = None
    try:
        if destination_path is not None:
            destination_path.parent.mkdir(parents=True, exist_ok=True)
            output_file = destination_path.open("wb")
        async for chunk in object_store.read_object_chunks(
            bucket=spec.bucket,
            object_key=spec.object_key,
        ):
            total_size += len(chunk)
            if total_size > spec.max_size_bytes:
                raise ObjectIntegrityError(ObjectIntegrityReason.MAX_SIZE_EXCEEDED)
            if (
                spec.expected_size_bytes is not None
                and total_size > spec.expected_size_bytes
            ):
                raise ObjectIntegrityError(ObjectIntegrityReason.SIZE_MISMATCH)
            if hasher is not None:
                hasher.update(chunk)
            if chunks is not None:
                chunks.append(chunk)
            if output_file is not None:
                output_file.write(chunk)
    except Exception:
        if output_file is not None:
            output_file.close()
        if destination_path is not None:
            destination_path.unlink(missing_ok=True)
        raise
    finally:
        if output_file is not None and not output_file.closed:
            output_file.close()

    if spec.expected_size_bytes is not None and total_size != spec.expected_size_bytes:
        if destination_path is not None:
            destination_path.unlink(missing_ok=True)
        raise ObjectIntegrityError(ObjectIntegrityReason.SIZE_MISMATCH)
    if hasher is not None and hasher.hexdigest() != spec.expected_sha256:
        if destination_path is not None:
            destination_path.unlink(missing_ok=True)
        raise ObjectIntegrityError(ObjectIntegrityReason.CHECKSUM_MISMATCH)
    return b"" if chunks is None else b"".join(chunks)
