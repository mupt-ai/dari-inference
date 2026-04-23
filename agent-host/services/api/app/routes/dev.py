"""Dev-only HTTP upload shim for the in-memory object store.

Mounted outside the versioned ``/v1`` prefix because it is not part of the
public API surface. Only active when the API is configured with the
``memory`` source-snapshot backend; in production, the object store is GCS
and this route is inert (returns 404 via the isinstance guard).
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import Response

from agent_host.execution import InMemoryObjectStore, SourceSnapshotObjectStore

from app.dependencies import get_source_snapshot_object_store

router = APIRouter(tags=["dev"])


@router.put("/_dev/object-upload/{token}", include_in_schema=False)
async def dev_object_upload(
    token: str,
    request: Request,
    object_store: SourceSnapshotObjectStore = Depends(get_source_snapshot_object_store),
) -> Response:
    """Accept a signed-URL PUT against the in-memory object store (local dev)."""
    if not isinstance(object_store, InMemoryObjectStore):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Dev upload endpoint is disabled.",
        )
    payload = await request.body()
    try:
        await object_store.accept_upload_token(token, payload)
    except KeyError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    return Response(status_code=status.HTTP_200_OK)
