"""Public file routes."""

from __future__ import annotations

from typing import BinaryIO

from fastapi import APIRouter, Depends, File as FastAPIFile, HTTPException, UploadFile
from fastapi import status
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.application import FileService, FileTooLargeError
from agent_host.contracts import UploadedFileResponseBody
from app.dependencies import get_db_session, get_file_service, get_principal_id

router = APIRouter(tags=["files"], include_in_schema=False)


@router.post(
    "/files",
    response_model=UploadedFileResponseBody,
    status_code=status.HTTP_201_CREATED,
)
async def upload_file(
    file: UploadFile = FastAPIFile(...),
    session: AsyncSession = Depends(get_db_session),
    principal_id: str = Depends(get_principal_id),
    file_service: FileService = Depends(get_file_service),
) -> UploadedFileResponseBody:
    """Upload a reusable file that can later be referenced by file ID."""
    try:
        created = await file_service.upload_file(
            session,
            filename=file.filename,
            content_type=file.content_type,
            fileobj=file.file,
            size_bytes=_measure_upload_size(file.file),
            principal_id=principal_id,
        )
    except FileTooLargeError as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    finally:
        await file.close()

    return UploadedFileResponseBody(
        id=created.id,
        filename=created.filename,
        size_bytes=created.size_bytes,
    )


def _measure_upload_size(fileobj: BinaryIO) -> int:
    current_position = fileobj.tell()
    fileobj.seek(0, 2)
    size_bytes = fileobj.tell()
    fileobj.seek(current_position)
    return size_bytes
