"""File upload domain helpers."""

from __future__ import annotations

from pathlib import PurePosixPath


def normalize_uploaded_filename(filename: str | None) -> str:
    """Normalize an uploaded filename to one safe leaf name."""
    if filename is None:
        raise ValueError("filename must be provided.")

    stripped = filename.strip()
    if not stripped:
        raise ValueError("filename must be provided.")

    normalized = PurePosixPath(stripped.replace("\\", "/")).name
    if normalized in {"", ".", ".."}:
        raise ValueError("filename must be a non-empty file name.")
    return normalized


def build_file_storage_key(file_id: str) -> str:
    """Build the internal object-store key for an uploaded file."""
    normalized_file_id = file_id.strip()
    if not normalized_file_id:
        raise ValueError("file_id must be non-empty.")
    return f"files/{normalized_file_id}"
