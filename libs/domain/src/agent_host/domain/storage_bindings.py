"""Domain helpers for customer storage bindings."""

from __future__ import annotations

from enum import StrEnum


class DeploymentEnvironment(StrEnum):
    """Deployment environments supported by the hosted platform."""

    DEV = "dev"
    PROD = "prod"


class StorageBindingProvider(StrEnum):
    """Supported customer storage binding providers."""

    GCS = "gcs"


def normalize_storage_base_prefix(
    value: str,
    *,
    label: str = "base_prefix",
) -> str:
    """Normalize a user-provided object-store prefix."""
    if not isinstance(value, str):
        raise ValueError(f"{label} must be a non-empty string.")

    stripped = value.strip().strip("/")
    if not stripped:
        raise ValueError(f"{label} must be non-empty.")

    segments: list[str] = []
    for segment in stripped.split("/"):
        normalized = segment.strip()
        if not normalized or normalized in {".", ".."}:
            raise ValueError(
                f"{label} must not contain empty, '.' or '..' path segments."
            )
        segments.append(normalized)
    return "/".join(segments)


def build_storage_binding_session_prefix(
    *,
    base_prefix: str,
    session_id: str,
) -> str:
    """Build the derived per-session object-store prefix for one binding."""
    normalized_prefix = normalize_storage_base_prefix(base_prefix)
    normalized_session_id = session_id.strip()
    if not normalized_session_id:
        raise ValueError("session_id must be non-empty.")
    return f"{normalized_prefix}/sessions/{normalized_session_id}"
