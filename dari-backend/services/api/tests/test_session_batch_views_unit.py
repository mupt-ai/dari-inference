from __future__ import annotations

from typing import Any

from fastapi import HTTPException
import pytest

from agent_host.application import SessionBatchAccessError, SessionBatchNotFoundError
from app.routes.v1.agent_runtime.session_batches import views as session_batch_views


class FakeBatchService:
    def __init__(self, error: Exception) -> None:
        self.error = error

    async def create_batch(self, *args: Any, **kwargs: Any) -> object:
        raise self.error

    async def get_batch(self, *args: Any, **kwargs: Any) -> object:
        raise self.error


@pytest.mark.asyncio
async def test_create_session_batch_translates_validation_errors() -> None:
    with pytest.raises(HTTPException) as exc_info:
        await session_batch_views.create_session_batch(
            payload=object(),  # type: ignore[arg-type]
            principal_id="org_123",
            user_id="user_123",
            session=object(),
            batch_service=FakeBatchService(ValueError("bad batch")),
        )

    assert exc_info.value.status_code == 400


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("error", "status_code"),
    [
        (SessionBatchNotFoundError("missing"), 404),
        (SessionBatchAccessError("denied"), 403),
    ],
)
async def test_get_session_batch_translates_errors(
    error: Exception,
    status_code: int,
) -> None:
    with pytest.raises(HTTPException) as exc_info:
        await session_batch_views.get_session_batch(
            "batch_123",
            principal_id="org_123",
            session=object(),
            batch_service=FakeBatchService(error),
        )

    assert exc_info.value.status_code == status_code
