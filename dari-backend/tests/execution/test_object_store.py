from __future__ import annotations

import io

from google.api_core.exceptions import NotFound
import pytest

from agent_host.execution.storage.object_store import (
    FileSystemObjectStore,
    GcsObjectStore,
    InMemoryObjectStore,
)


@pytest.mark.asyncio
async def test_in_memory_object_store_round_trips_and_chunks() -> None:
    store = InMemoryObjectStore()

    await store.write_object(
        bucket="bucket",
        object_key="path/object.txt",
        content_type="text/plain",
        payload=b"hello world",
    )
    assert await store.get_object_metadata(
        bucket="bucket", object_key="path/object.txt"
    )
    assert [
        chunk
        async for chunk in store.read_object_chunks(
            bucket="bucket", object_key="path/object.txt", chunk_size=5
        )
    ] == [b"hello", b" worl", b"d"]

    await store.delete_object(bucket="bucket", object_key="path/object.txt")
    assert (
        await store.get_object_metadata(bucket="bucket", object_key="path/object.txt")
        is None
    )
    with pytest.raises(FileNotFoundError):
        [
            chunk
            async for chunk in store.read_object_chunks(
                bucket="bucket", object_key="path/object.txt"
            )
        ]


@pytest.mark.asyncio
async def test_file_system_object_store_round_trips_files(tmp_path) -> None:
    store = FileSystemObjectStore(root=tmp_path)

    await store.write_object(
        bucket="bucket",
        object_key="nested/object.txt",
        content_type="text/plain",
        payload=b"hello",
    )

    assert (
        await store.get_object_metadata(bucket="bucket", object_key="nested/object.txt")
    ).size_bytes == 5
    assert [
        chunk
        async for chunk in store.read_object_chunks(
            bucket="bucket", object_key="nested/object.txt", chunk_size=2
        )
    ] == [b"he", b"ll", b"o"]
    await store.delete_object(bucket="bucket", object_key="nested/object.txt")
    await store.delete_object(bucket="bucket", object_key="nested/missing.txt")
    assert (
        await store.get_object_metadata(bucket="bucket", object_key="missing") is None
    )

    with pytest.raises(FileNotFoundError):
        [
            chunk
            async for chunk in store.read_object_chunks(
                bucket="bucket", object_key="missing"
            )
        ]
    with pytest.raises(ValueError, match="stay within root"):
        store._path(bucket="bucket", object_key="../escape")


@pytest.mark.asyncio
async def test_gcs_object_store_sync_operations() -> None:
    class FakeBlob:
        def __init__(self) -> None:
            self.size = 12
            self.deleted = False
            self.uploads: list[object] = []
            self.missing = False

        def delete(self) -> None:
            self.deleted = True

        def upload_from_string(self, payload: bytes, *, content_type: str) -> None:
            self.uploads.append((payload, content_type))

        def open(self, mode: str) -> io.BytesIO:
            assert mode == "rb"
            if self.missing:
                raise NotFound("missing")
            return io.BytesIO(b"abcdef")

    class FakeBucket:
        def __init__(self, blob: FakeBlob) -> None:
            self.blob_ref = blob
            self.missing_metadata = False

        def blob(self, object_key: str) -> FakeBlob:
            return self.blob_ref

        def get_blob(self, object_key: str) -> FakeBlob | None:
            return None if self.missing_metadata else self.blob_ref

    class FakeClient:
        def __init__(self, bucket: FakeBucket) -> None:
            self.bucket_ref = bucket

        def bucket(self, bucket_name: str) -> FakeBucket:
            return self.bucket_ref

    blob = FakeBlob()
    bucket = FakeBucket(blob)
    store = GcsObjectStore(client=FakeClient(bucket))

    assert (
        await store.get_object_metadata(bucket="bucket", object_key="object")
    ).size_bytes == 12
    bucket.missing_metadata = True
    assert await store.get_object_metadata(bucket="bucket", object_key="object") is None

    await store.write_object(
        bucket="bucket",
        object_key="object",
        content_type="text/plain",
        payload=b"payload",
    )
    assert blob.uploads == [(b"payload", "text/plain")]

    assert [
        chunk
        async for chunk in store.read_object_chunks(
            bucket="bucket", object_key="object", chunk_size=2
        )
    ] == [b"ab", b"cd", b"ef"]
    await store.delete_object(bucket="bucket", object_key="object")
    assert blob.deleted is True

    blob.missing = True
    with pytest.raises(FileNotFoundError, match="bucket/object"):
        [
            chunk
            async for chunk in store.read_object_chunks(
                bucket="bucket", object_key="object"
            )
        ]
