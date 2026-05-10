"""Store large PI provider requests by ref across Temporal boundaries."""

from __future__ import annotations

from typing import Any

from agent_host.contracts import PiProviderCallRequest, PiWorkflowSnapshotRef
from agent_host.contracts.payload_helpers import (
    minified_json_dumps,
    require_dict,
    utf8_size,
)

from .snapshot_store import ObjectStorePiWorkflowSnapshotStore

_PROVIDER_REQUEST_REF_KEY = "_dariProviderRequestRef"
_MAX_INLINE_PROVIDER_REQUEST_BYTES = 256 * 1024


async def store_provider_request_by_ref_in_next_action(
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
    serialized = minified_json_dumps(request)
    if utf8_size(serialized) <= _MAX_INLINE_PROVIDER_REQUEST_BYTES:
        return next_action

    ref = await snapshot_store.write_json(
        session_id=session_id,
        payload={"schemaVersion": 1, "providerRequest": request},
    )
    stored_by_ref = dict(next_action)
    stored_by_ref["request"] = _provider_request_ref_payload(ref, utf8_size(serialized))
    return stored_by_ref


async def resolve_provider_call_request(
    *,
    snapshot_store: ObjectStorePiWorkflowSnapshotStore | None,
    request: PiProviderCallRequest,
) -> PiProviderCallRequest:
    """Resolve a by-ref provider request before invoking pi-ai."""
    ref_payload = _provider_request_ref_from_request(request)
    if ref_payload is None:
        return request
    if snapshot_store is None:
        raise RuntimeError(
            "Provider request ref cannot be resolved without a snapshot store."
        )
    bundle = await snapshot_store.read_json(_ref_from_payload(ref_payload))
    full_request = bundle.get("providerRequest")
    if not isinstance(full_request, dict):
        raise RuntimeError("Provider request ref payload is missing providerRequest.")
    return PiProviderCallRequest(
        kind=request.kind,
        model_json=require_dict(full_request, "model", label="provider request ref"),
        context_json=require_dict(
            full_request, "context", label="provider request ref"
        ),
        options_json=require_dict(
            full_request, "options", label="provider request ref"
        ),
    )


def _provider_request_ref_payload(
    ref: PiWorkflowSnapshotRef, original_bytes: int
) -> dict[str, object]:
    ref_payload = {
        "bucket": ref.bucket,
        "objectKey": ref.object_key,
        "schemaVersion": ref.schema_version,
        "originalBytes": original_bytes,
    }
    return {
        "model": {_PROVIDER_REQUEST_REF_KEY: ref_payload},
        "context": {_PROVIDER_REQUEST_REF_KEY: ref_payload},
        "options": {_PROVIDER_REQUEST_REF_KEY: ref_payload},
    }


def _provider_request_ref_from_request(
    request: PiProviderCallRequest,
) -> dict[str, object] | None:
    for payload in (request.model_json, request.context_json, request.options_json):
        ref_payload = payload.get(_PROVIDER_REQUEST_REF_KEY)
        if isinstance(ref_payload, dict):
            return ref_payload
    return None


def _ref_from_payload(ref_payload: dict[str, object]) -> PiWorkflowSnapshotRef:
    object_key = ref_payload.get("objectKey")
    if not isinstance(object_key, str) or not object_key:
        raise RuntimeError("Provider request ref is missing objectKey.")
    bucket = ref_payload.get("bucket")
    if bucket is not None and not isinstance(bucket, str):
        raise RuntimeError("Provider request ref bucket must be a string.")
    schema_version = ref_payload.get("schemaVersion", 1)
    if not isinstance(schema_version, int):
        raise RuntimeError("Provider request ref schemaVersion must be an integer.")
    return PiWorkflowSnapshotRef(
        object_key=object_key,
        bucket=bucket,
        schema_version=schema_version,
    )
