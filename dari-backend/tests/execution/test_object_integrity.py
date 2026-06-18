from __future__ import annotations

from collections.abc import AsyncIterator
import hashlib
from pathlib import Path

import pytest

from agent_host.execution.storage.object_integrity import (
    ObjectIntegrityError,
    ObjectIntegrityReason,
    ObjectIntegritySpec,
    copy_verified_object_to_path,
    read_verified_object_bytes,
    verify_object_integrity,
)
from agent_host.execution.storage.object_store import StoredObjectMetadata


class _ChunkStore:
    def __init__(self, chunks: list[bytes], *, metadata_size: int | None) -> None:
        self._chunks = chunks
        self._metadata_size = metadata_size

    async def get_object_metadata(
        self, *, bucket: str, object_key: str
    ) -> StoredObjectMetadata | None:
        del bucket, object_key
        if self._metadata_size is None:
            return None
        return StoredObjectMetadata(size_bytes=self._metadata_size)

    async def read_object_chunks(
        self, *, bucket: str, object_key: str, chunk_size: int = 65536
    ) -> AsyncIterator[bytes]:
        del bucket, object_key, chunk_size
        for chunk in self._chunks:
            yield chunk


def _spec(
    *,
    expected_sha256: str | None = None,
    expected_size_bytes: int | None = None,
    max_size_bytes: int = 100,
) -> ObjectIntegritySpec:
    return ObjectIntegritySpec(
        bucket="bucket",
        object_key="object",
        expected_sha256=expected_sha256,
        expected_size_bytes=expected_size_bytes,
        max_size_bytes=max_size_bytes,
    )


@pytest.mark.asyncio
async def test_object_integrity_rejects_invalid_limits_and_missing_metadata() -> None:
    store = _ChunkStore([], metadata_size=0)
    with pytest.raises(ValueError, match="positive"):
        await verify_object_integrity(store, _spec(max_size_bytes=0))

    with pytest.raises(FileNotFoundError, match="bucket/object"):
        await read_verified_object_bytes(
            _ChunkStore([], metadata_size=None),
            _spec(),
        )


@pytest.mark.asyncio
async def test_object_integrity_size_limits_cover_metadata_and_stream_edges() -> None:
    with pytest.raises(ObjectIntegrityError) as metadata_error:
        await verify_object_integrity(
            _ChunkStore([b"abcdef"], metadata_size=6),
            _spec(max_size_bytes=5),
        )
    assert metadata_error.value.reason is ObjectIntegrityReason.MAX_SIZE_EXCEEDED

    with pytest.raises(ObjectIntegrityError) as stream_limit_error:
        await verify_object_integrity(
            _ChunkStore([b"abc", b"def"], metadata_size=4),
            _spec(max_size_bytes=5),
        )
    assert stream_limit_error.value.reason is ObjectIntegrityReason.MAX_SIZE_EXCEEDED

    with pytest.raises(ObjectIntegrityError) as stream_size_error:
        await verify_object_integrity(
            _ChunkStore([b"abc", b"def"], metadata_size=4),
            _spec(expected_size_bytes=4),
        )
    assert stream_size_error.value.reason is ObjectIntegrityReason.SIZE_MISMATCH

    with pytest.raises(ObjectIntegrityError) as short_read_error:
        await verify_object_integrity(
            _ChunkStore([b"ab"], metadata_size=4),
            _spec(expected_size_bytes=4),
        )
    assert short_read_error.value.reason is ObjectIntegrityReason.SIZE_MISMATCH


@pytest.mark.asyncio
async def test_copy_verified_object_to_path_writes_valid_stream(tmp_path: Path) -> None:
    destination = tmp_path / "object.bin"

    await copy_verified_object_to_path(
        _ChunkStore([b"abc", b"def"], metadata_size=6),
        _spec(
            expected_sha256=hashlib.sha256(b"abcdef").hexdigest(),
            expected_size_bytes=6,
        ),
        destination,
    )

    assert destination.read_bytes() == b"abcdef"


@pytest.mark.asyncio
async def test_copy_verified_object_to_path_removes_partial_file_on_failure(
    tmp_path: Path,
) -> None:
    destination = tmp_path / "object.bin"

    with pytest.raises(ObjectIntegrityError) as excinfo:
        await copy_verified_object_to_path(
            _ChunkStore([b"abc", b"def"], metadata_size=6),
            _spec(expected_sha256=hashlib.sha256(b"wrong").hexdigest()),
            destination,
        )

    assert excinfo.value.reason is ObjectIntegrityReason.CHECKSUM_MISMATCH
    assert not destination.exists()


@pytest.mark.asyncio
async def test_copy_verified_object_to_path_removes_partial_file_on_stream_mismatch(
    tmp_path: Path,
) -> None:
    destination = tmp_path / "object.bin"

    with pytest.raises(ObjectIntegrityError) as excinfo:
        await copy_verified_object_to_path(
            _ChunkStore([b"abc", b"def"], metadata_size=4),
            _spec(expected_size_bytes=4),
            destination,
        )

    assert excinfo.value.reason is ObjectIntegrityReason.SIZE_MISMATCH
    assert not destination.exists()


@pytest.mark.asyncio
async def test_copy_verified_object_to_path_removes_short_read_file(
    tmp_path: Path,
) -> None:
    destination = tmp_path / "object.bin"

    with pytest.raises(ObjectIntegrityError) as excinfo:
        await copy_verified_object_to_path(
            _ChunkStore([b"ab"], metadata_size=4),
            _spec(expected_size_bytes=4),
            destination,
        )

    assert excinfo.value.reason is ObjectIntegrityReason.SIZE_MISMATCH
    assert not destination.exists()
