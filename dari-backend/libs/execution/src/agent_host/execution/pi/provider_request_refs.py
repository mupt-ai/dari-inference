"""Store large Pi provider requests by ref across Temporal boundaries."""

from __future__ import annotations

from typing import Any

from agent_host.contracts import PiProviderCallRequest, PiWorkflowSnapshotRef
from agent_host.contracts.helpers.json_payloads import minified_json_dumps, utf8_size
from agent_host.contracts.helpers.payload_fields import require_dict

from .snapshot_store import ObjectStorePiWorkflowSnapshotStore

_PROVIDER_REQUEST_STORED_BY_REF_KEY = "storedByRef"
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
    if request.request_ref is None:
        return request
    if snapshot_store is None:
        raise RuntimeError(
            "Provider request ref cannot be resolved without a snapshot store."
        )
    bundle = await snapshot_store.read_json(request.request_ref)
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
    return {
        _PROVIDER_REQUEST_STORED_BY_REF_KEY: True,
        "bucket": ref.bucket,
        "objectKey": ref.object_key,
        "schemaVersion": ref.schema_version,
        "originalBytes": original_bytes,
    }
