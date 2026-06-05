"""Store large LLM provider requests by ref across Temporal boundaries."""

from __future__ import annotations

from typing import Any, Protocol

from agent_host.contracts import RuntimeLlmCallRequest, RuntimeStateRef
from agent_host.contracts.helpers.json_payloads import minified_json_dumps, utf8_size
from agent_host.contracts.helpers.payload_fields import require_dict

_PROVIDER_REQUEST_STORED_BY_REF_KEY = "stored_by_ref"
_MAX_INLINE_PROVIDER_REQUEST_BYTES = 256 * 1024


class ProviderRequestStore(Protocol):
    async def write_json(self, *, session_id: str, payload: dict) -> RuntimeStateRef:
        """Persist one JSON payload and return a runtime state reference."""
        ...

    async def read_json(self, ref: RuntimeStateRef) -> dict:
        """Load one JSON payload from a runtime state reference."""
        ...


async def store_provider_request_by_ref_in_next_action(
    *,
    snapshot_store: ProviderRequestStore,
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
    snapshot_store: ProviderRequestStore | None,
    request: RuntimeLlmCallRequest,
) -> RuntimeLlmCallRequest:
    """Resolve a by-ref provider request before invoking the provider runner."""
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
    return RuntimeLlmCallRequest(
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
    ref: RuntimeStateRef, original_bytes: int
) -> dict[str, object]:
    return {
        _PROVIDER_REQUEST_STORED_BY_REF_KEY: True,
        "bucket": ref.bucket,
        "object_key": ref.object_key,
        "schema_version": ref.schema_version,
        "original_bytes": original_bytes,
    }
