"""Generic object-store abstractions used by Agent Host services."""

from __future__ import annotations

import asyncio
from contextlib import suppress
from io import BytesIO
from pathlib import Path
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, AsyncIterator, BinaryIO, Protocol

import google.auth
from google.api_core.exceptions import NotFound
from google.auth import credentials as google_auth_credentials
from google.auth.transport import requests as google_auth_requests

from .upload_tokens import UploadTarget, UploadTokenRegistry

SIGNED_URL_SIGNING_SCOPES = ("https://www.googleapis.com/auth/cloud-platform",)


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


class ObjectStore(Protocol):
    """Storage operations required by persisted platform blobs."""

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

    async def write_object(
        self,
        *,
        bucket: str,
        object_key: str,
        content_type: str,
        payload: bytes,
    ) -> None: ...

    async def write_object_file(
        self,
        *,
        bucket: str,
        object_key: str,
        content_type: str,
        fileobj: BinaryIO,
    ) -> None: ...

    def read_object_chunks(
        self, *, bucket: str, object_key: str, chunk_size: int = 65536
    ) -> AsyncIterator[bytes]: ...


class InMemoryObjectStore:
    """Test-only in-memory object store.

    When ``upload_base_url`` is provided, ``create_signed_upload`` returns
    real HTTP URLs (e.g. ``http://localhost:28081/_dev/object-upload/<token>``)
    instead of the opaque ``memory://`` scheme. That lets external HTTP
    clients (like the dari CLI) complete the signed-URL PUT against an
    endpoint the API service exposes for local development.
    """

    def __init__(self, *, upload_base_url: str | None = None) -> None:
        self._objects: dict[tuple[str, str], bytes] = {}
        self._uploads = UploadTokenRegistry()
        self._upload_base_url = upload_base_url.rstrip("/") if upload_base_url else None

    async def create_signed_upload(
        self,
        *,
        bucket: str,
        object_key: str,
        content_type: str,
        size_bytes: int,
    ) -> SignedUpload:
        del content_type

        token = self._uploads.reserve(
            bucket=bucket,
            object_key=object_key,
            size_bytes=size_bytes,
        )
        if self._upload_base_url is not None:
            upload_url = f"{self._upload_base_url}/_dev/object-upload/{token}"
        else:
            upload_url = f"memory://upload/{token}"
        return SignedUpload(
            upload_url=upload_url,
            upload_headers={},
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=15),
        )

    async def upload_bytes(self, upload_url: str, payload: bytes) -> None:
        token = self._extract_token(upload_url)
        if token is None:
            raise KeyError(f"Unknown upload URL {upload_url!r}.")
        target = self._uploads.pop(token, actual_size_bytes=len(payload))
        self._store_new_object(target, payload)

    async def accept_upload_token(self, token: str, payload: bytes) -> None:
        """Store one upload by its raw token.

        Used by the dev HTTP upload handler so it doesn't have to reconstruct
        the full signed URL just to call ``upload_bytes``.
        """
        target = self._uploads.pop(token, actual_size_bytes=len(payload))
        self._store_new_object(target, payload)

    async def accept_upload_token_file(
        self,
        token: str,
        fileobj: BinaryIO,
        *,
        size_bytes: int,
    ) -> None:
        target = self._uploads.pop(token, actual_size_bytes=size_bytes)
        fileobj.seek(0)
        payload = fileobj.read()
        if len(payload) != size_bytes:
            raise ValueError("Uploaded archive stream size changed while reading.")
        self._store_new_object(target, payload)

    def upload_token_size_bytes(self, token: str) -> int:
        return self._uploads.size_bytes(token)

    def _store_new_object(self, target: UploadTarget, payload: bytes) -> None:
        key = (target.bucket, target.object_key)
        if key in self._objects:
            raise FileExistsError(
                f"Object already exists at {target.bucket}/{target.object_key}."
            )
        self._objects[key] = payload

    @staticmethod
    def _extract_token(upload_url: str) -> str | None:
        if upload_url.startswith("memory://upload/"):
            return upload_url.removeprefix("memory://upload/") or None
        marker = "/_dev/object-upload/"
        idx = upload_url.find(marker)
        if idx == -1:
            return None
        return upload_url[idx + len(marker) :] or None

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

    async def write_object_file(
        self,
        *,
        bucket: str,
        object_key: str,
        content_type: str,
        fileobj: BinaryIO,
    ) -> None:
        del content_type
        fileobj.seek(0)
        self._objects[(bucket, object_key)] = fileobj.read()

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

    def __init__(self, *, root: str | Path, upload_base_url: str | None = None) -> None:
        self._root = Path(root)
        self._uploads = UploadTokenRegistry()
        self._upload_base_url = upload_base_url.rstrip("/") if upload_base_url else None

    async def create_signed_upload(
        self,
        *,
        bucket: str,
        object_key: str,
        content_type: str,
        size_bytes: int,
    ) -> SignedUpload:
        del content_type
        token = self._uploads.reserve(
            bucket=bucket,
            object_key=object_key,
            size_bytes=size_bytes,
        )
        upload_url = (
            f"{self._upload_base_url}/_dev/object-upload/{token}"
            if self._upload_base_url is not None
            else f"file://upload/{token}"
        )
        return SignedUpload(
            upload_url=upload_url,
            upload_headers={},
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=15),
        )

    async def accept_upload_token(self, token: str, payload: bytes) -> None:
        target = self._uploads.pop(token, actual_size_bytes=len(payload))
        path = self._path(bucket=target.bucket, object_key=target.object_key)
        self._ensure_shared_directory(path.parent)
        await asyncio.to_thread(_write_bytes_exclusive, path, payload)

    async def accept_upload_token_file(
        self,
        token: str,
        fileobj: BinaryIO,
        *,
        size_bytes: int,
    ) -> None:
        target = self._uploads.pop(token, actual_size_bytes=size_bytes)
        path = self._path(bucket=target.bucket, object_key=target.object_key)
        self._ensure_shared_directory(path.parent)
        fileobj.seek(0)
        copied_size = await asyncio.to_thread(_copy_file_exclusive, fileobj, path)
        if copied_size != size_bytes:
            with suppress(FileNotFoundError):
                path.unlink()
            raise ValueError("Uploaded archive stream size changed while reading.")

    def upload_token_size_bytes(self, token: str) -> int:
        return self._uploads.size_bytes(token)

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

    async def write_object_file(
        self,
        *,
        bucket: str,
        object_key: str,
        content_type: str,
        fileobj: BinaryIO,
    ) -> None:
        del content_type
        path = self._path(bucket=bucket, object_key=object_key)
        self._ensure_shared_directory(path.parent)
        fileobj.seek(0)
        await asyncio.to_thread(_copy_file, fileobj, path)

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
        upload_url_ttl: timedelta = timedelta(minutes=15),
    ) -> None:
        self._client = client
        self._upload_url_ttl = upload_url_ttl
        self._signed_url_credentials: Any | None = None
        self._auth_request: Any | None = None

    async def create_signed_upload(
        self,
        *,
        bucket: str,
        object_key: str,
        content_type: str,
        size_bytes: int,
    ) -> SignedUpload:
        del size_bytes

        expires_at = datetime.now(timezone.utc) + self._upload_url_ttl
        return await asyncio.to_thread(
            self._create_signed_upload_sync,
            bucket,
            object_key,
            content_type,
            expires_at,
        )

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

    async def write_object_file(
        self,
        *,
        bucket: str,
        object_key: str,
        content_type: str,
        fileobj: BinaryIO,
    ) -> None:
        await asyncio.to_thread(
            self._write_object_file_sync,
            bucket,
            object_key,
            content_type,
            fileobj,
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
                except self._get_not_found_error() as exc:
                    raise FileNotFoundError(
                        f"No object stored at {bucket}/{object_key}."
                    ) from exc
                if not chunk:
                    break
                yield chunk
        finally:
            await asyncio.to_thread(fileobj.close)

    def _create_signed_upload_sync(
        self,
        bucket: str,
        object_key: str,
        content_type: str,
        expires_at: datetime,
    ) -> SignedUpload:
        client = self._get_client()
        blob = client.bucket(bucket).blob(object_key)
        upload_url = blob.generate_signed_url(
            version="v4",
            expiration=expires_at,
            method="PUT",
            content_type=content_type,
            query_parameters={"ifGenerationMatch": "0"},
            **self._get_signed_url_auth_kwargs(client),
        )
        return SignedUpload(
            upload_url=upload_url,
            upload_headers={"Content-Type": content_type},
            expires_at=expires_at,
        )

    def _get_signed_url_auth_kwargs(self, client: Any) -> dict[str, str]:
        credentials = self._get_signed_url_credentials(client)
        if isinstance(credentials, google_auth_credentials.Signing):
            return {"credentials": credentials}

        if not getattr(credentials, "valid", False) or getattr(
            credentials, "service_account_email", None
        ) in (None, "", "default"):
            credentials.refresh(self._get_auth_request())

        service_account_email = getattr(credentials, "service_account_email", None)
        access_token = getattr(credentials, "token", None)
        if service_account_email in (None, "", "default") or not access_token:
            raise RuntimeError(
                "GCS signed URL generation requires a service account email and "
                "access token when runtime credentials do not expose a private key."
            )

        return {
            "service_account_email": service_account_email,
            "access_token": access_token,
        }

    def _get_signed_url_credentials(self, client: Any) -> Any:
        if self._signed_url_credentials is not None:
            return self._signed_url_credentials

        client_credentials = getattr(client, "_credentials", None)
        if client_credentials is None:
            credentials, _ = google.auth.default(scopes=SIGNED_URL_SIGNING_SCOPES)
            self._signed_url_credentials = credentials
            return credentials

        if isinstance(client_credentials, google_auth_credentials.Signing):
            self._signed_url_credentials = client_credentials
            return client_credentials

        if hasattr(client_credentials, "with_scopes"):
            self._signed_url_credentials = client_credentials.with_scopes(
                SIGNED_URL_SIGNING_SCOPES
            )
            return self._signed_url_credentials

        credentials, _ = google.auth.default(scopes=SIGNED_URL_SIGNING_SCOPES)
        self._signed_url_credentials = credentials
        return credentials

    def _get_auth_request(self) -> Any:
        if self._auth_request is None:
            self._auth_request = google_auth_requests.Request()
        return self._auth_request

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
        not_found = self._get_not_found_error()
        with suppress(not_found):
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

    def _write_object_file_sync(
        self,
        bucket: str,
        object_key: str,
        content_type: str,
        fileobj: BinaryIO,
    ) -> None:
        fileobj.seek(0)
        blob = self._get_client().bucket(bucket).blob(object_key)
        blob.upload_from_file(fileobj, rewind=True, content_type=content_type)

    def _download_bytes_sync(self, bucket: str, object_key: str) -> bytes:
        blob = self._get_client().bucket(bucket).blob(object_key)
        try:
            return blob.download_as_bytes()
        except self._get_not_found_error() as exc:
            raise FileNotFoundError(
                f"No object stored at {bucket}/{object_key}."
            ) from exc

    def _open_blob_reader_sync(self, bucket: str, object_key: str) -> BinaryIO:
        blob = self._get_client().bucket(bucket).blob(object_key)
        if hasattr(blob, "open"):
            try:
                return blob.open("rb")
            except self._get_not_found_error() as exc:
                raise FileNotFoundError(
                    f"No object stored at {bucket}/{object_key}."
                ) from exc
        return BytesIO(self._download_bytes_sync(bucket, object_key))

    def _get_client(self) -> Any:
        return self._client

    @staticmethod
    def _get_not_found_error() -> type[Exception]:
        return NotFound


def _write_bytes_exclusive(path: Path, payload: bytes) -> None:
    with path.open("xb") as fileobj:
        fileobj.write(payload)


def _copy_file(fileobj: BinaryIO, path: Path) -> int:
    copied_size = 0
    with path.open("wb") as output:
        while chunk := fileobj.read(65536):
            copied_size += len(chunk)
            output.write(chunk)
    return copied_size


def _copy_file_exclusive(fileobj: BinaryIO, path: Path) -> int:
    copied_size = 0
    with path.open("xb") as output:
        while chunk := fileobj.read(65536):
            copied_size += len(chunk)
            output.write(chunk)
    return copied_size


# Backward-compatible aliases while source snapshot code still uses the older names.
SourceSnapshotObjectStore = ObjectStore
InMemorySourceSnapshotObjectStore = InMemoryObjectStore
FileSystemSourceSnapshotObjectStore = FileSystemObjectStore
GcsSourceSnapshotObjectStore = GcsObjectStore
