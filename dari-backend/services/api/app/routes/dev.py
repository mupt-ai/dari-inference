"""Dev-only HTTP upload shim for local development object stores.

Mounted outside the versioned ``/v1`` prefix because it is not part of the
public API surface. Only active when the API object store supports local upload
tokens; in production, the object store is GCS and this route is inert.
"""

from __future__ import annotations

from tempfile import SpooledTemporaryFile
from typing import BinaryIO

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import Response

from agent_host.execution import SourceSnapshotObjectStore

from app.dependencies import get_source_snapshot_object_store

router = APIRouter(tags=["dev"])

_DEV_UPLOAD_MEMORY_SPOOL_BYTES = 1024 * 1024


@router.put("/_dev/object-upload/{token}", include_in_schema=False)
async def dev_object_upload(
    token: str,
    request: Request,
    object_store: SourceSnapshotObjectStore = Depends(get_source_snapshot_object_store),
) -> Response:
    """Accept a signed-URL PUT against a local object store (local dev)."""
    if not callable(getattr(object_store, "accept_upload_token", None)):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Dev upload endpoint is disabled.",
        )
    try:
        await _receive_local_upload(object_store, token, request)
    except KeyError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except FileExistsError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Upload target has already been written.",
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    return Response(status_code=status.HTTP_200_OK)


async def _receive_local_upload(
    object_store: SourceSnapshotObjectStore,
    token: str,
    request: Request,
) -> None:
    expected_size = int(getattr(object_store, "upload_token_size_bytes")(token))
    content_length = _declared_content_length(request)
    if content_length is not None and content_length > expected_size:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail="Upload exceeded the reserved snapshot size.",
        )

    with SpooledTemporaryFile(max_size=_DEV_UPLOAD_MEMORY_SPOOL_BYTES) as upload:
        size_bytes = await _copy_request_body(request, upload, expected_size)
        if size_bytes != expected_size:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Upload size did not match the reserved snapshot size.",
            )
        upload.seek(0)
        await _commit_local_upload(object_store, token, upload, size_bytes=size_bytes)


async def _copy_request_body(
    request: Request,
    upload: BinaryIO,
    expected_size: int,
) -> int:
    size_bytes = 0
    async for chunk in request.stream():
        size_bytes += len(chunk)
        if size_bytes > expected_size:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail="Upload exceeded the reserved snapshot size.",
            )
        upload.write(chunk)
    return size_bytes


async def _commit_local_upload(
    object_store: SourceSnapshotObjectStore,
    token: str,
    upload: BinaryIO,
    *,
    size_bytes: int,
) -> None:
    accept_upload_token_file = getattr(object_store, "accept_upload_token_file", None)
    if callable(accept_upload_token_file):
        await accept_upload_token_file(token, upload, size_bytes=size_bytes)
        return

    accept_upload_token = getattr(object_store, "accept_upload_token")
    await accept_upload_token(token, upload.read())


def _declared_content_length(request: Request) -> int | None:
    raw_content_length = request.headers.get("content-length")
    if raw_content_length is None:
        return None
    try:
        content_length = int(raw_content_length)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Content-Length must be an integer.",
        ) from exc
    if content_length < 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Content-Length must be non-negative.",
        )
    return content_length
