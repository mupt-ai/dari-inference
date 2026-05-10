"""Compact large PI provider requests across Temporal activity boundaries."""

from __future__ import annotations

import json
from typing import Any

from agent_host.contracts import PiProviderCallRequest, PiWorkflowSnapshotRef

from .snapshot_store import ObjectStorePiWorkflowSnapshotStore

_PROVIDER_REQUEST_REF_KEY = "_dariProviderRequestRef"
_MAX_INLINE_PROVIDER_REQUEST_BYTES = 256 * 1024


async def compact_provider_request_in_next_action(
    *,
    snapshot_store: ObjectStorePiWorkflowSnapshotStore,
    session_id: str,
    next_action: dict[str, Any],
) -> dict[str, Any]:
    """Replace oversized call_llm request payloads with object-store refs."""
    if next_action.get("type") != "call_llm":
        return next_action
    request = next_action.get("request")
    if not isinstance(request, dict):
        return next_action
    serialized = _json_dumps(request)
    if _utf8_size(serialized) <= _MAX_INLINE_PROVIDER_REQUEST_BYTES:
        return next_action

    ref = await snapshot_store.write_json(
        session_id=session_id,
        payload={"schemaVersion": 1, "providerRequest": request},
    )
    compacted = dict(next_action)
    compacted["request"] = _compact_request_payload(ref, _utf8_size(serialized))
    return compacted


async def resolve_provider_call_request(
    *,
    snapshot_store: ObjectStorePiWorkflowSnapshotStore | None,
    request: PiProviderCallRequest,
) -> PiProviderCallRequest:
    """Resolve a compact provider request before invoking pi-ai."""
    marker = _provider_request_ref_from_request(request)
    if marker is None:
        return request
    if snapshot_store is None:
        raise RuntimeError(
            "Provider request ref cannot be resolved without a snapshot store."
        )
    bundle = await snapshot_store.read_json(_ref_from_marker(marker))
    full_request = bundle.get("providerRequest")
    if not isinstance(full_request, dict):
        raise RuntimeError("Provider request ref payload is missing providerRequest.")
    return PiProviderCallRequest(
        kind=request.kind,
        model_json=_require_dict(full_request, "model"),
        context_json=_require_dict(full_request, "context"),
        options_json=_require_dict(full_request, "options"),
    )


def _compact_request_payload(
    ref: PiWorkflowSnapshotRef, original_bytes: int
) -> dict[str, object]:
    marker = {
        "bucket": ref.bucket,
        "objectKey": ref.object_key,
        "schemaVersion": ref.schema_version,
        "originalBytes": original_bytes,
    }
    return {
        "model": {_PROVIDER_REQUEST_REF_KEY: marker},
        "context": {_PROVIDER_REQUEST_REF_KEY: marker},
        "options": {_PROVIDER_REQUEST_REF_KEY: marker},
    }


def _provider_request_ref_from_request(
    request: PiProviderCallRequest,
) -> dict[str, object] | None:
    for payload in (request.model_json, request.context_json, request.options_json):
        marker = payload.get(_PROVIDER_REQUEST_REF_KEY)
        if isinstance(marker, dict):
            return marker
    return None


def _ref_from_marker(marker: dict[str, object]) -> PiWorkflowSnapshotRef:
    object_key = marker.get("objectKey")
    if not isinstance(object_key, str) or not object_key:
        raise RuntimeError("Provider request ref is missing objectKey.")
    bucket = marker.get("bucket")
    if bucket is not None and not isinstance(bucket, str):
        raise RuntimeError("Provider request ref bucket must be a string.")
    schema_version = marker.get("schemaVersion", 1)
    if not isinstance(schema_version, int):
        raise RuntimeError("Provider request ref schemaVersion must be an integer.")
    return PiWorkflowSnapshotRef(
        object_key=object_key,
        bucket=bucket,
        schema_version=schema_version,
    )


def _require_dict(payload: dict[str, object], key: str) -> dict:
    value = payload.get(key)
    if not isinstance(value, dict):
        raise RuntimeError(f"Provider request ref payload is missing {key}.")
    return value


def _json_dumps(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, default=str, separators=(",", ":"))


def _utf8_size(value: str) -> int:
    return len(value.encode("utf-8"))
