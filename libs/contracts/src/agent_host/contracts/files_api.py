"""HTTP transport schemas for uploaded file routes."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict


class UploadedFileResponseBody(BaseModel):
    """Documented uploaded-file response payload."""

    model_config = ConfigDict(extra="forbid")

    id: str
    filename: str
    size_bytes: int
