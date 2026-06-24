"""Public source snapshot routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.application import (
    ManifestValidationError,
    SourceSnapshotAccessError,
    SourceSnapshotInUseError,
    SourceSnapshotNotFoundError,
    SourceSnapshotNotReadyError,
    SourceSnapshotService,
    build_create_source_snapshot_request,
)
from agent_host.contracts import (
    CreateSourceSnapshotPayload,
    CreateSourceSnapshotResponseBody,
    FinalizeSourceSnapshotResponseBody,
    SourceSnapshotManifestResponseBody,
)
from app.dependencies import (
    get_api_key_id,
    get_db_session,
    get_principal_id,
    get_source_snapshot_service,
)

router = APIRouter(
    prefix="/source-snapshots",
    tags=["source-snapshots"],
    include_in_schema=False,
)


@router.post(
    "",
    response_model=CreateSourceSnapshotResponseBody,
    status_code=status.HTTP_201_CREATED,
)
async def create_source_snapshot(
    payload: CreateSourceSnapshotPayload,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
    principal_id: str = Depends(get_principal_id),
    api_key_id: str = Depends(get_api_key_id),
    source_snapshot_service: SourceSnapshotService = Depends(
        get_source_snapshot_service
    ),
) -> CreateSourceSnapshotResponseBody:
    """Reserve an immutable upload target for a source archive."""
    try:
        created = await source_snapshot_service.create_source_snapshot(
            session,
            build_create_source_snapshot_request(
                archive_sha256=payload.sha256,
                size_bytes=payload.size_bytes,
                metadata=payload.metadata,
            ),
            principal_id=principal_id,
            api_key_id=api_key_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return CreateSourceSnapshotResponseBody(
        source_snapshot_id=created.source_snapshot_id,
        upload_url=_public_upload_url(created.upload_url, request),
        upload_headers=created.upload_headers,
        expires_at=created.expires_at.isoformat(),
        status=created.status.value,
    )


def _public_upload_url(upload_url: str, request: Request) -> str:
    """Rewrite dev local-store uploads to the API origin used by this request."""
    upload_prefixes = ("memory://upload/", "file://upload/")
    prefix = next(
        (item for item in upload_prefixes if upload_url.startswith(item)),
        None,
    )
    if prefix is None:
        return upload_url

    token = upload_url.removeprefix(prefix)
    return str(request.url_for("dev_object_upload", token=token))


@router.post(
    "/{source_snapshot_id}/finalize",
    response_model=FinalizeSourceSnapshotResponseBody,
)
async def finalize_source_snapshot(
    source_snapshot_id: str,
    session: AsyncSession = Depends(get_db_session),
    principal_id: str = Depends(get_principal_id),
    source_snapshot_service: SourceSnapshotService = Depends(
        get_source_snapshot_service
    ),
) -> FinalizeSourceSnapshotResponseBody:
    """Verify an uploaded source archive and mark it ready or failed."""
    try:
        finalized = await source_snapshot_service.finalize_source_snapshot(
            session,
            source_snapshot_id,
            principal_id=principal_id,
        )
    except SourceSnapshotNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except SourceSnapshotAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc

    return FinalizeSourceSnapshotResponseBody(
        source_snapshot_id=finalized.source_snapshot_id,
        status=finalized.status.value,
        failure_reason=finalized.failure_reason,
    )


@router.get(
    "/{source_snapshot_id}/manifest",
    response_model=SourceSnapshotManifestResponseBody,
    response_model_exclude_none=True,
)
async def get_source_snapshot_manifest(
    source_snapshot_id: str,
    session: AsyncSession = Depends(get_db_session),
    principal_id: str = Depends(get_principal_id),
    source_snapshot_service: SourceSnapshotService = Depends(
        get_source_snapshot_service
    ),
) -> SourceSnapshotManifestResponseBody:
    """Parse the uploaded bundle and return its normalized manifest."""
    try:
        manifest, system_prompt = await source_snapshot_service.load_snapshot_manifest(
            session,
            source_snapshot_id,
            principal_id=principal_id,
        )
    except SourceSnapshotNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except SourceSnapshotAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except SourceSnapshotNotReadyError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ManifestValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return SourceSnapshotManifestResponseBody(
        source_snapshot_id=source_snapshot_id,
        manifest=manifest,
        system_prompt=system_prompt,
    )


@router.delete(
    "/{source_snapshot_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
)
async def delete_source_snapshot(
    source_snapshot_id: str,
    session: AsyncSession = Depends(get_db_session),
    principal_id: str = Depends(get_principal_id),
    source_snapshot_service: SourceSnapshotService = Depends(
        get_source_snapshot_service
    ),
) -> Response:
    """Delete an unreferenced source snapshot and its stored object."""
    try:
        await source_snapshot_service.delete_source_snapshot(
            session,
            source_snapshot_id,
            principal_id=principal_id,
        )
    except SourceSnapshotNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except SourceSnapshotAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except SourceSnapshotInUseError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    return Response(status_code=status.HTTP_204_NO_CONTENT)
