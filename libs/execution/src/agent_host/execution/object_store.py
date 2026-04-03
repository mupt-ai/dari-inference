"""Object-store abstractions for source snapshot blobs."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import AsyncIterator, Protocol
from uuid import uuid4


@dataclass(frozen=True, slots=True)
class SignedUpload:
    """Opaque upload instructions for a direct-to-object-store write."""

    upload_url: str
    upload_headers: dict[str, str]
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class StoredObjectMetadata:
    """Metadata returned for an uploaded object."""

    size_bytes: int


class SourceSnapshotObjectStore(Protocol):
    """Storage operations required by the source snapshot flow."""

    async def create_signed_upload(
        self,
        *,
        bucket: str,
        object_key: str,
        content_type: str,
        size_bytes: int,
    ) -> SignedUpload: ...

    async def get_object_metadata(
        self, *, bucket: str, object_key: str
    ) -> StoredObjectMetadata | None: ...

    async def delete_object(self, *, bucket: str, object_key: str) -> None: ...

    def read_object_chunks(
        self, *, bucket: str, object_key: str, chunk_size: int = 65536
    ) -> AsyncIterator[bytes]: ...


class InMemorySourceSnapshotObjectStore:
    """Test-only in-memory object store."""

    def __init__(self) -> None:
        self._objects: dict[tuple[str, str], bytes] = {}
        self._uploads: dict[str, tuple[str, str]] = {}

    async def create_signed_upload(
        self,
        *,
        bucket: str,
        object_key: str,
        content_type: str,
        size_bytes: int,
    ) -> SignedUpload:
        del content_type
        del size_bytes

        token = uuid4().hex
        self._uploads[token] = (bucket, object_key)
        return SignedUpload(
            upload_url=f"memory://upload/{token}",
            upload_headers={},
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=15),
        )

    async def upload_bytes(self, upload_url: str, payload: bytes) -> None:
        token = upload_url.removeprefix("memory://upload/")
        if not token or token not in self._uploads:
            raise KeyError(f"Unknown upload URL {upload_url!r}.")

        bucket, object_key = self._uploads[token]
        self._objects[(bucket, object_key)] = payload

    async def get_object_metadata(
        self, *, bucket: str, object_key: str
    ) -> StoredObjectMetadata | None:
        payload = self._objects.get((bucket, object_key))
        if payload is None:
            return None

        return StoredObjectMetadata(size_bytes=len(payload))

    async def delete_object(self, *, bucket: str, object_key: str) -> None:
        self._objects.pop((bucket, object_key), None)

    async def read_object_chunks(
        self, *, bucket: str, object_key: str, chunk_size: int = 65536
    ) -> AsyncIterator[bytes]:
        payload = self._objects.get((bucket, object_key))
        if payload is None:
            raise FileNotFoundError(f"No object stored at {bucket}/{object_key}.")

        for index in range(0, len(payload), chunk_size):
            yield payload[index : index + chunk_size]
