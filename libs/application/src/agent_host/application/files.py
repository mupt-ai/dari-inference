"""Application services for uploaded file flows."""

from __future__ import annotations

from contextlib import suppress
from typing import BinaryIO

from sqlalchemy.ext.asyncio import AsyncSession

from .errors import FileTooLargeError
from agent_host.contracts import UploadedFileResponse
from agent_host.db import File
from agent_host.domain import (
    build_file_storage_key,
    generate_prefixed_id,
    normalize_uploaded_filename,
)
from agent_host.execution import ObjectStore

DEFAULT_CONTENT_TYPE = "application/octet-stream"


class FileService:
    """Store uploaded file content and durable metadata."""

    def __init__(
        self,
        *,
        bucket: str,
        object_store: ObjectStore,
        max_size_bytes: int,
    ) -> None:
        if max_size_bytes <= 0:
            raise ValueError("max_size_bytes must be positive.")
        self._bucket = bucket
        self._object_store = object_store
        self._max_size_bytes = max_size_bytes

    async def upload_file(
        self,
        session: AsyncSession,
        *,
        filename: str | None,
        content_type: str | None,
        fileobj: BinaryIO,
        size_bytes: int,
        principal_id: str,
    ) -> UploadedFileResponse:
        """Persist an uploaded file and return its durable identity."""
        normalized_filename = normalize_uploaded_filename(filename)
        normalized_content_type = _normalize_content_type(content_type)
        if size_bytes > self._max_size_bytes:
            raise FileTooLargeError(
                "Uploaded file exceeds the maximum allowed size of "
                f"{self._max_size_bytes} bytes."
            )
        file_id = generate_prefixed_id("file")
        storage_key = build_file_storage_key(file_id)

        await self._object_store.write_object_file(
            bucket=self._bucket,
            object_key=storage_key,
            content_type=normalized_content_type or DEFAULT_CONTENT_TYPE,
            fileobj=fileobj,
        )

        session.add(
            File(
                id=file_id,
                filename=normalized_filename,
                size_bytes=size_bytes,
                content_type=normalized_content_type,
                bucket=self._bucket,
                storage_key=storage_key,
                created_by_principal_id=principal_id,
            )
        )
        try:
            await session.commit()
        except Exception:
            await session.rollback()
            with suppress(Exception):
                await self._object_store.delete_object(
                    bucket=self._bucket,
                    object_key=storage_key,
                )
            raise

        return UploadedFileResponse(
            id=file_id,
            filename=normalized_filename,
            size_bytes=size_bytes,
        )


def _normalize_content_type(content_type: str | None) -> str | None:
    if content_type is None:
        return None
    stripped = content_type.strip()
    return stripped or None
