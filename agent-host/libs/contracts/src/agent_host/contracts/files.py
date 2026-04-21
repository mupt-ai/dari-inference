"""Contracts for uploaded file resources."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class UploadedFileResponse:
    """Canonical uploaded-file response returned from the application layer."""

    id: str
    filename: str
    size_bytes: int
