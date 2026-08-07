"""Version checks for retained routing request representations."""

from __future__ import annotations

from typing import cast

from agent_host.contracts import RoutingRequestBlobFormat
from agent_host.db import RoutingRequest

SUPPORTED_REQUEST_BLOB_FORMATS = frozenset(
    {"chat_projection_v1", "interaction_request_v1"}
)


def routing_request_blob_format(
    record: RoutingRequest,
) -> RoutingRequestBlobFormat | None:
    """Return the stored request format, rejecting inconsistent rows."""
    if record.request_blob_key is None:
        return None
    value = record.request_blob_format
    if value not in SUPPORTED_REQUEST_BLOB_FORMATS:
        raise RuntimeError(
            f"Routing request {record.id!r} has unsupported request blob format "
            f"{value!r}."
        )
    return cast(RoutingRequestBlobFormat, value)
