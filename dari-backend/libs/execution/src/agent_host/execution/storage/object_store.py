"""Generic object-store abstractions used by Dari backend services."""

from __future__ import annotations

import asyncio
from contextlib import suppress
from pathlib import Path
from dataclasses import dataclass
from typing import Any, AsyncIterator, BinaryIO, Protocol

from google.api_core.exceptions import NotFound


@dataclass(frozen=True, slots=True)
class StoredObjectMetadata:
    """Metadata returned for an uploaded object."""

    size_bytes: int


class ObjectStore(Protocol):
    """Storage operations required by persisted platform blobs."""

    async def get_object_metadata(
        self, *, bucket: str, object_key: str
    ) -> StoredObjectMetadata | None: ...

    async def delete_object(self, *, bucket: str, object_key: str) -> None: ...

    async def write_object(
        self,
        *,
        bucket: str,
        object_key: str,
        content_type: str,
        payload: bytes,
    ) -> None: ...

    def read_object_chunks(
        self, *, bucket: str, object_key: str, chunk_size: int = 65536
    ) -> AsyncIterator[bytes]: ...


class InMemoryObjectStore:
    """Test-only in-memory object store."""

    def __init__(self) -> None:
        self._objects: dict[tuple[str, str], bytes] = {}

    async def get_object_metadata(
        self, *, bucket: str, object_key: str
    ) -> StoredObjectMetadata | None:
        payload = self._objects.get((bucket, object_key))
        if payload is None:
            return None

        return StoredObjectMetadata(size_bytes=len(payload))

    async def delete_object(self, *, bucket: str, object_key: str) -> None:
        self._objects.pop((bucket, object_key), None)

    async def write_object(
        self,
        *,
        bucket: str,
        object_key: str,
        content_type: str,
        payload: bytes,
    ) -> None:
        del content_type
        self._objects[(bucket, object_key)] = payload

    async def read_object_chunks(
        self, *, bucket: str, object_key: str, chunk_size: int = 65536
    ) -> AsyncIterator[bytes]:
        payload = self._objects.get((bucket, object_key))
        if payload is None:
            raise FileNotFoundError(f"No object stored at {bucket}/{object_key}.")

        for index in range(0, len(payload), chunk_size):
            yield payload[index : index + chunk_size]


class FileSystemObjectStore:
    """Local shared filesystem object store for Docker Compose development."""

    def __init__(self, *, root: str | Path) -> None:
        self._root = Path(root)

    async def get_object_metadata(
        self, *, bucket: str, object_key: str
    ) -> StoredObjectMetadata | None:
        path = self._path(bucket=bucket, object_key=object_key)
        if not path.exists():
            return None
        return StoredObjectMetadata(size_bytes=path.stat().st_size)

    async def delete_object(self, *, bucket: str, object_key: str) -> None:
        with suppress(FileNotFoundError):
            self._path(bucket=bucket, object_key=object_key).unlink()

    async def write_object(
        self,
        *,
        bucket: str,
        object_key: str,
        content_type: str,
        payload: bytes,
    ) -> None:
        del content_type
        path = self._path(bucket=bucket, object_key=object_key)
        self._ensure_shared_directory(path.parent)
        await asyncio.to_thread(path.write_bytes, payload)

    async def read_object_chunks(
        self, *, bucket: str, object_key: str, chunk_size: int = 65536
    ) -> AsyncIterator[bytes]:
        path = self._path(bucket=bucket, object_key=object_key)
        if not path.exists():
            raise FileNotFoundError(f"No object stored at {bucket}/{object_key}.")
        with path.open("rb") as fileobj:
            while chunk := await asyncio.to_thread(fileobj.read, chunk_size):
                yield chunk

    def _path(self, *, bucket: str, object_key: str) -> Path:
        relative = Path(bucket, *Path(object_key).parts)
        if relative.is_absolute() or ".." in relative.parts:
            raise ValueError(
                "Object store paths must be relative and stay within root."
            )
        return self._root / relative

    def _ensure_shared_directory(self, path: Path) -> None:
        path.mkdir(parents=True, exist_ok=True)
        current = self._root
        with suppress(FileNotFoundError, PermissionError):
            current.chmod(0o777)
        for part in path.relative_to(self._root).parts:
            current = current / part
            with suppress(FileNotFoundError, PermissionError):
                current.chmod(0o777)


class GcsObjectStore:
    """GCS-backed object store used by the API service in Cloud Run."""

    def __init__(
        self,
        *,
        client: Any,
    ) -> None:
        self._client = client

    async def get_object_metadata(
        self, *, bucket: str, object_key: str
    ) -> StoredObjectMetadata | None:
        return await asyncio.to_thread(
            self._get_object_metadata_sync,
            bucket,
            object_key,
        )

    async def delete_object(self, *, bucket: str, object_key: str) -> None:
        await asyncio.to_thread(self._delete_object_sync, bucket, object_key)

    async def write_object(
        self,
        *,
        bucket: str,
        object_key: str,
        content_type: str,
        payload: bytes,
    ) -> None:
        await asyncio.to_thread(
            self._write_object_sync,
            bucket,
            object_key,
            content_type,
            payload,
        )

    async def read_object_chunks(
        self, *, bucket: str, object_key: str, chunk_size: int = 65536
    ) -> AsyncIterator[bytes]:
        fileobj = await asyncio.to_thread(
            self._open_blob_reader_sync,
            bucket,
            object_key,
        )
        try:
            while True:
                try:
                    chunk = await asyncio.to_thread(fileobj.read, chunk_size)
                except NotFound as exc:
                    raise FileNotFoundError(
                        f"No object stored at {bucket}/{object_key}."
                    ) from exc
                if not chunk:
                    break
                yield chunk
        finally:
            await asyncio.to_thread(fileobj.close)

    def _get_object_metadata_sync(
        self,
        bucket: str,
        object_key: str,
    ) -> StoredObjectMetadata | None:
        blob = self._get_client().bucket(bucket).get_blob(object_key)
        if blob is None or blob.size is None:
            return None
        return StoredObjectMetadata(size_bytes=int(blob.size))

    def _delete_object_sync(self, bucket: str, object_key: str) -> None:
        blob = self._get_client().bucket(bucket).blob(object_key)
        with suppress(NotFound):
            blob.delete()

    def _write_object_sync(
        self,
        bucket: str,
        object_key: str,
        content_type: str,
        payload: bytes,
    ) -> None:
        blob = self._get_client().bucket(bucket).blob(object_key)
        blob.upload_from_string(payload, content_type=content_type)

    def _open_blob_reader_sync(self, bucket: str, object_key: str) -> BinaryIO:
        blob = self._get_client().bucket(bucket).blob(object_key)
        try:
            return blob.open("rb")
        except NotFound as exc:
            raise FileNotFoundError(
                f"No object stored at {bucket}/{object_key}."
            ) from exc

    def _get_client(self) -> Any:
        return self._client
