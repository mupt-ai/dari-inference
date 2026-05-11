"""Store large managed-tool inputs/results by ref across Temporal boundaries."""

from __future__ import annotations

import re
from typing import Any, Literal
from uuid import uuid4

from agent_host.contracts import PiWorkflowSnapshotRef
from agent_host.contracts.payload_helpers import (
    minified_json_dumps,
    truncate_utf8,
    utf8_size,
)

from .snapshot_store import ObjectStorePiWorkflowSnapshotStore

_TOOL_INPUT_REF_KEY = "_dariToolInputRef"
_TOOL_RESULT_REF_KEY = "_dariToolResultRef"
_REF_KIND = "object_store"
_MAX_INLINE_TOOL_PAYLOAD_BYTES = 32 * 1024
_MAX_TEMPORAL_PREVIEW_BYTES = 8 * 1024
PayloadKind = Literal["input", "result"]


def tool_result_ref_key() -> str:
    return _TOOL_RESULT_REF_KEY


async def store_tool_input_by_ref_in_next_action(
    *,
    snapshot_store: ObjectStorePiWorkflowSnapshotStore,
    session_id: str,
    next_action: dict[str, Any],
    external_tool_names: frozenset[str] = frozenset(),
) -> dict[str, Any]:
    """Replace oversized managed call_tool input payloads with object-store refs."""
    if next_action.get("type") != "call_tool":
        return next_action
    tool_name = next_action.get("tool")
    if isinstance(tool_name, str) and tool_name in external_tool_names:
        return next_action
    tool_call_id = _tool_call_id_from_action(next_action)
    stored_input = await store_tool_input_by_ref_for_temporal(
        snapshot_store=snapshot_store,
        session_id=session_id,
        tool_call_id=tool_call_id,
        tool_input=next_action.get("input"),
    )
    if stored_input is next_action.get("input"):
        return next_action
    stored_by_ref = dict(next_action)
    stored_by_ref["input"] = stored_input
    return stored_by_ref


async def store_tool_input_by_ref_for_temporal(
    *,
    snapshot_store: ObjectStorePiWorkflowSnapshotStore,
    session_id: str,
    tool_call_id: str,
    tool_input: object,
) -> object:
    return await _store_tool_payload_by_ref_for_temporal(
        snapshot_store=snapshot_store,
        session_id=session_id,
        tool_call_id=tool_call_id,
        payload=tool_input,
        payload_kind="input",
    )


async def store_tool_result_by_ref_for_temporal(
    *,
    snapshot_store: ObjectStorePiWorkflowSnapshotStore | None,
    session_id: str,
    tool_call_id: str,
    result: object,
) -> object:
    """Store large results in object storage and return a small Temporal payload.

    The workflow carries the small by-ref payload. The next PI advance activity
    resolves it back to the full result before handing it to PI, so the agent's
    persisted PI state still contains the complete tool output.
    """
    if snapshot_store is None:
        serialized = minified_json_dumps(result)
        if utf8_size(serialized) <= _MAX_INLINE_TOOL_PAYLOAD_BYTES:
            return result
        raise RuntimeError(
            "Large tool result cannot be stored without an object store."
        )
    return await _store_tool_payload_by_ref_for_temporal(
        snapshot_store=snapshot_store,
        session_id=session_id,
        tool_call_id=tool_call_id,
        payload=result,
        payload_kind="result",
    )


async def resolve_tool_input_ref(
    *,
    snapshot_store: ObjectStorePiWorkflowSnapshotStore,
    payload: object,
) -> object:
    """Resolve one by-ref tool input payload before executing a managed tool."""
    if not isinstance(payload, dict):
        return payload
    ref_payload = payload.get(_TOOL_INPUT_REF_KEY)
    if not (isinstance(ref_payload, dict) and ref_payload.get("kind") == _REF_KIND):
        return payload
    bundle = await snapshot_store.read_json(
        _ref_from_payload(ref_payload, label="input")
    )
    if "toolInput" not in bundle:
        raise RuntimeError("Tool input ref payload is missing toolInput.")
    return bundle["toolInput"]


async def resolve_tool_result_refs(
    *,
    snapshot_store: ObjectStorePiWorkflowSnapshotStore,
    payload: object,
) -> object:
    """Resolve by-ref tool results inside a PI advance input payload."""
    if isinstance(payload, list):
        return [
            await resolve_tool_result_refs(snapshot_store=snapshot_store, payload=item)
            for item in payload
        ]
    if not isinstance(payload, dict):
        return payload

    ref_payload = payload.get(_TOOL_RESULT_REF_KEY)
    if isinstance(ref_payload, dict) and ref_payload.get("kind") == _REF_KIND:
        bundle = await snapshot_store.read_json(
            _ref_from_payload(ref_payload, label="result")
        )
        tool_result = bundle.get("toolResult")
        if tool_result is None:
            raise RuntimeError("Tool result ref payload is missing toolResult.")
        return tool_result

    return {
        key: await resolve_tool_result_refs(
            snapshot_store=snapshot_store, payload=value
        )
        for key, value in payload.items()
    }


async def _store_tool_payload_by_ref_for_temporal(
    *,
    snapshot_store: ObjectStorePiWorkflowSnapshotStore,
    session_id: str,
    tool_call_id: str,
    payload: object,
    payload_kind: PayloadKind,
) -> object:
    serialized = minified_json_dumps(payload)
    serialized_bytes = utf8_size(serialized)
    if serialized_bytes <= _MAX_INLINE_TOOL_PAYLOAD_BYTES:
        return payload

    ref = await snapshot_store.write_json(
        session_id=session_id,
        payload={"schemaVersion": 1, _stored_payload_key(payload_kind): payload},
        object_key=_tool_payload_object_key(
            session_id=session_id,
            tool_call_id=tool_call_id,
            payload_kind=payload_kind,
        ),
    )
    return _tool_payload_ref_payload(
        value=payload,
        ref=ref,
        payload_kind=payload_kind,
        original_bytes=serialized_bytes,
    )


def _tool_payload_ref_payload(
    *,
    value: object,
    ref: PiWorkflowSnapshotRef,
    payload_kind: PayloadKind,
    original_bytes: int,
) -> dict[str, object]:
    preview = _preview_for_payload(value, payload_kind=payload_kind)
    ref_payload = _ref_payload_from_ref(ref, original_bytes=original_bytes)
    if payload_kind == "input":
        return {
            "preview": preview,
            "details": {
                "temporalPayloadStoredByRef": True,
                "fullInputObjectKey": ref.object_key,
                "originalBytes": original_bytes,
            },
            _TOOL_INPUT_REF_KEY: ref_payload,
        }
    return {
        "content": [
            {
                "type": "text",
                "text": (
                    preview
                    + "\n\n[Full tool result omitted from Temporal payload; "
                    + "stored in object storage and restored before PI advances.]"
                ),
            }
        ],
        "details": {
            "temporalPayloadStoredByRef": True,
            "fullResultObjectKey": ref.object_key,
            "originalBytes": original_bytes,
        },
        _TOOL_RESULT_REF_KEY: ref_payload,
    }


def _preview_for_payload(value: object, *, payload_kind: PayloadKind) -> str:
    rendered = (
        _render_result_preview(value)
        if payload_kind == "result"
        else minified_json_dumps(value)
    )
    prefix, omitted = truncate_utf8(rendered, _MAX_TEMPORAL_PREVIEW_BYTES)
    if omitted == 0:
        return rendered
    return f"{prefix}\n\n[Preview truncated by Dari: {omitted} bytes omitted.]"


def _render_result_preview(value: object) -> str:
    if isinstance(value, dict):
        content = value.get("content")
        if isinstance(content, list):
            texts = [
                item.get("text")
                for item in content
                if isinstance(item, dict) and isinstance(item.get("text"), str)
            ]
            if texts:
                return "\n".join(texts)
    if isinstance(value, str):
        return value
    return minified_json_dumps(value)


def _ref_payload_from_ref(
    ref: PiWorkflowSnapshotRef,
    *,
    original_bytes: int,
) -> dict[str, object]:
    return {
        "kind": _REF_KIND,
        "bucket": ref.bucket,
        "objectKey": ref.object_key,
        "schemaVersion": ref.schema_version,
        "originalBytes": original_bytes,
    }


def _ref_from_payload(
    ref_payload: dict[str, object], *, label: PayloadKind
) -> PiWorkflowSnapshotRef:
    object_key = ref_payload.get("objectKey")
    if not isinstance(object_key, str) or not object_key:
        raise RuntimeError(f"Tool {label} ref is missing objectKey.")
    bucket = ref_payload.get("bucket")
    if bucket is not None and not isinstance(bucket, str):
        raise RuntimeError(f"Tool {label} ref bucket must be a string.")
    schema_version = ref_payload.get("schemaVersion", 1)
    if not isinstance(schema_version, int):
        raise RuntimeError(f"Tool {label} ref schemaVersion must be an integer.")
    return PiWorkflowSnapshotRef(
        object_key=object_key,
        bucket=bucket,
        schema_version=schema_version,
    )


def _tool_payload_object_key(
    *,
    session_id: str,
    tool_call_id: str,
    payload_kind: PayloadKind,
) -> str:
    normalized_session_id = session_id.strip()
    if not normalized_session_id:
        raise ValueError("session_id must be non-empty.")
    if normalized_session_id.startswith("/") or any(
        part in {"", ".", ".."} for part in normalized_session_id.split("/")
    ):
        raise ValueError(f"Invalid session_id {session_id!r}.")
    safe_tool_call_id = re.sub(r"[^A-Za-z0-9_.-]", "_", tool_call_id.strip())
    if not safe_tool_call_id:
        safe_tool_call_id = "tool-call"
    payload_directory = "tool-inputs" if payload_kind == "input" else "tool-results"
    return (
        f"session-runtimes/pi/{normalized_session_id}/{payload_directory}/"
        f"{safe_tool_call_id}/{uuid4()}.json"
    )


def _stored_payload_key(payload_kind: PayloadKind) -> str:
    return "toolInput" if payload_kind == "input" else "toolResult"


def _tool_call_id_from_action(next_action: dict[str, Any]) -> str:
    tool_call_id = next_action.get("toolCallId") or next_action.get("callId")
    if not isinstance(tool_call_id, str) or not tool_call_id:
        raise RuntimeError("Large tool input cannot be stored without a tool call id.")
    return tool_call_id
