"""OpenAI-compatible error response helpers."""

from __future__ import annotations


def build_error_response(
    *,
    message: str,
    error_type: str,
    param: str | None,
    code: str,
    request_id: str | None = None,
    metadata: dict[str, object] | None = None,
) -> dict[str, object]:
    """Build an OpenAI-style error envelope."""
    error: dict[str, object] = {
        "message": message,
        "type": error_type,
        "param": param,
        "code": code,
    }
    if request_id is not None:
        error["request_id"] = request_id
    if metadata is not None:
        error["metadata"] = metadata
    return {"error": error}
