"""Workspace path helpers."""

from __future__ import annotations

from pathlib import PurePosixPath


def normalize_workspace_path(path: str | None) -> str:
    """Normalize a public workspace path into one safe relative path."""
    if path is None:
        return ""

    raw = path.strip()
    if raw in {"", "/"}:
        return ""

    candidate = raw.replace("\\", "/")
    if candidate.startswith("/"):
        candidate = candidate[1:]

    normalized = PurePosixPath(candidate)
    parts: list[str] = []
    for part in normalized.parts:
        if part in {"", "."}:
            continue
        if part == "..":
            raise ValueError("workspace path must stay within the session workspace")
        parts.append(part)
    return "/".join(parts)


def public_workspace_path(relative_path: str) -> str:
    """Return the API-visible workspace path for one normalized relative path."""
    normalized = normalize_workspace_path(relative_path)
    return "/" if not normalized else f"/{normalized}"


def join_workspace_path(base_path: str, child_name: str) -> str:
    """Join one normalized workspace path with one direct child name."""
    base = normalize_workspace_path(base_path)
    child = child_name.strip().replace("\\", "/")
    if not child or "/" in child or child in {".", ".."}:
        raise ValueError("workspace child name must be one direct path segment")
    if not base:
        return child
    return f"{base}/{child}"
