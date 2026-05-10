"""Compact large managed-tool results across Temporal activity boundaries."""

from __future__ import annotations

import json
from pathlib import PurePosixPath
import re
from typing import Any

_TOOL_RESULTS_ROOT = PurePosixPath(".dari") / "agent-resources" / "tool-results"
_TOOL_RESULT_REF_KEY = "_dariToolResultRef"
_TOOL_RESULT_REF_KIND = "sandbox_file"
_MAX_INLINE_TOOL_RESULT_BYTES = 32 * 1024
_MAX_TEMPORAL_PREVIEW_BYTES = 8 * 1024


def tool_result_ref_key() -> str:
    return _TOOL_RESULT_REF_KEY


async def compact_tool_result_for_temporal(
    *,
    sandbox: Any,
    tool_call_id: str,
    result: object,
) -> object:
    """Store large results in the sandbox and return a small Temporal payload.

    The workflow carries the compact payload. The next PI advance activity resolves
    it back to the full result before handing it to PI, so the agent's persisted PI
    state still contains the complete tool output.
    """
    serialized = _json_dumps(result)
    serialized_bytes = _utf8_size(serialized)
    if serialized_bytes <= _MAX_INLINE_TOOL_RESULT_BYTES:
        return result

    relative_path = _tool_result_relative_path(tool_call_id)
    absolute_path = str(PurePosixPath(sandbox.workspace_root).joinpath(relative_path))
    await sandbox.write_file(absolute_path, serialized)
    return _compact_result_payload(
        result=result,
        relative_path=str(relative_path),
        original_bytes=serialized_bytes,
    )


async def resolve_tool_result_refs(
    *,
    sandbox: Any,
    payload: object,
) -> object:
    """Resolve compact tool-result refs inside a PI advance input payload."""
    if isinstance(payload, list):
        return [
            await resolve_tool_result_refs(sandbox=sandbox, payload=item)
            for item in payload
        ]
    if not isinstance(payload, dict):
        return payload

    ref = payload.get(_TOOL_RESULT_REF_KEY)
    if isinstance(ref, dict) and ref.get("kind") == _TOOL_RESULT_REF_KIND:
        path = ref.get("path")
        if not isinstance(path, str) or not path:
            raise RuntimeError("Tool result ref is missing a sandbox path.")
        full_payload = await sandbox.read_file(
            str(
                PurePosixPath(sandbox.workspace_root).joinpath(
                    _validate_relative_path(path)
                )
            )
        )
        return json.loads(full_payload.decode("utf-8"))

    return {
        key: await resolve_tool_result_refs(sandbox=sandbox, payload=value)
        for key, value in payload.items()
    }


def _compact_result_payload(
    *,
    result: object,
    relative_path: str,
    original_bytes: int,
) -> dict[str, object]:
    preview = _truncate_preview(_render_result_preview(result))
    return {
        "content": [
            {
                "type": "text",
                "text": (
                    preview
                    + "\n\n[Full tool result omitted from Temporal payload; "
                    + f"stored at {relative_path} and restored before PI advances.]"
                ),
            }
        ],
        "details": {
            "temporalPayloadCompacted": True,
            "fullResultPath": relative_path,
            "originalBytes": original_bytes,
        },
        _TOOL_RESULT_REF_KEY: {
            "kind": _TOOL_RESULT_REF_KIND,
            "path": relative_path,
            "originalBytes": original_bytes,
        },
    }


def _tool_result_relative_path(tool_call_id: str) -> PurePosixPath:
    safe_tool_call_id = re.sub(r"[^A-Za-z0-9_.-]", "_", tool_call_id) or "tool-call"
    return _TOOL_RESULTS_ROOT / f"{safe_tool_call_id}.json"


def _validate_relative_path(path: str) -> PurePosixPath:
    relative = PurePosixPath(path)
    if relative.is_absolute() or any(
        part in {"", ".", ".."} for part in relative.parts
    ):
        raise RuntimeError("Tool result ref path must stay within the workspace.")
    return relative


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
    return _json_dumps(value)


def _truncate_preview(value: str) -> str:
    encoded = value.encode("utf-8")
    if len(encoded) <= _MAX_TEMPORAL_PREVIEW_BYTES:
        return value
    prefix = encoded[:_MAX_TEMPORAL_PREVIEW_BYTES].decode("utf-8", errors="ignore")
    omitted = len(encoded) - len(prefix.encode("utf-8"))
    return f"{prefix}\n\n[Preview truncated by Dari: {omitted} bytes omitted.]"


def _json_dumps(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, default=str, separators=(",", ":"))


def _utf8_size(value: str) -> int:
    return len(value.encode("utf-8"))
