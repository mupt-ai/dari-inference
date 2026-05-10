"""Durable PI workflow snapshot storage helpers.

The TypeScript PI worker currently owns snapshot persistence. Sandbox-native PI
stepping needs the Python session worker to read and write the same snapshot
bundle shape before handing it to a sandbox-side runner.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
from typing import Any
from uuid import uuid4
import re

from agent_host.contracts import PiWorkflowSnapshotRef
from agent_host.contracts.payload_helpers import require_dict, value_error

from ..storage.object_store import ObjectStore

SNAPSHOT_SCHEMA_VERSION = 1
SNAPSHOT_CONTENT_TYPE = "application/json"


@dataclass(frozen=True, slots=True)
class PiSteppableSnapshotBundle:
    """Opaque upstream PI steppable snapshot persisted between boundaries."""

    snapshot: dict[str, Any]
    schema_version: int = SNAPSHOT_SCHEMA_VERSION

    def to_json_dict(self) -> dict[str, Any]:
        return {
            "schemaVersion": self.schema_version,
            "snapshot": self.snapshot,
        }

    @classmethod
    def from_json_dict(cls, payload: object) -> "PiSteppableSnapshotBundle":
        if not isinstance(payload, dict):
            raise ValueError("PI steppable snapshot bundle must be a JSON object.")
        snapshot = require_dict(
            payload, "snapshot", label="PI workflow snapshot", error=value_error
        )
        schema_version = payload.get("schemaVersion", SNAPSHOT_SCHEMA_VERSION)
        if not isinstance(schema_version, int):
            raise ValueError("PI steppable snapshot schemaVersion must be an integer.")
        return cls(snapshot=snapshot, schema_version=schema_version)


@dataclass(frozen=True, slots=True)
class PiWorkflowSnapshotBundle:
    """Serializable PI loop state persisted between Temporal steps."""

    environment: dict[str, Any]
    session_log: dict[str, Any]
    workflow_state: dict[str, Any]
    schema_version: int = SNAPSHOT_SCHEMA_VERSION
    last_terminal_messages: tuple[Any, ...] | None = None

    def to_json_dict(self) -> dict[str, Any]:
        """Return the TypeScript snapshot-store wire shape."""
        payload: dict[str, Any] = {
            "environment": self.environment,
            "sessionLog": self.session_log,
            "workflowState": self.workflow_state,
            "schemaVersion": self.schema_version,
        }
        if self.last_terminal_messages is not None:
            payload["lastTerminalMessages"] = list(self.last_terminal_messages)
        return payload

    @classmethod
    def from_json_dict(cls, payload: object) -> "PiWorkflowSnapshotBundle":
        if not isinstance(payload, dict):
            raise ValueError("PI workflow snapshot bundle must be a JSON object.")
        environment = require_dict(
            payload, "environment", label="PI workflow snapshot", error=value_error
        )
        session_log = require_dict(
            payload, "sessionLog", label="PI workflow snapshot", error=value_error
        )
        workflow_state = require_dict(
            payload, "workflowState", label="PI workflow snapshot", error=value_error
        )
        schema_version = payload.get("schemaVersion", SNAPSHOT_SCHEMA_VERSION)
        if not isinstance(schema_version, int):
            raise ValueError("PI workflow snapshot schemaVersion must be an integer.")
        raw_terminal_messages = payload.get("lastTerminalMessages")
        if raw_terminal_messages is not None and not isinstance(
            raw_terminal_messages, list
        ):
            raise ValueError(
                "PI workflow snapshot lastTerminalMessages must be an array."
            )
        return cls(
            environment=environment,
            session_log=session_log,
            workflow_state=workflow_state,
            schema_version=schema_version,
            last_terminal_messages=(
                None if raw_terminal_messages is None else tuple(raw_terminal_messages)
            ),
        )


class ObjectStorePiWorkflowSnapshotStore:
    """Persist PI workflow snapshots in the platform object store."""

    def __init__(self, *, object_store: ObjectStore, bucket: str) -> None:
        if not bucket.strip():
            raise ValueError("PI workflow snapshot bucket must be non-empty.")
        self._object_store = object_store
        self._bucket = bucket

    async def read_json(self, ref: PiWorkflowSnapshotRef) -> dict[str, Any]:
        bucket = ref.bucket or self._bucket
        chunks = [
            chunk
            async for chunk in self._object_store.read_object_chunks(
                bucket=bucket,
                object_key=_validate_snapshot_object_key(ref.object_key),
            )
        ]
        payload = b"".join(chunks).decode("utf-8")
        decoded = json.loads(payload)
        if not isinstance(decoded, dict):
            raise ValueError("PI snapshot payload must be a JSON object.")
        return decoded

    async def write_json(
        self,
        *,
        session_id: str,
        payload: dict[str, Any],
        schema_version: int = SNAPSHOT_SCHEMA_VERSION,
        object_key: str | None = None,
    ) -> PiWorkflowSnapshotRef:
        object_key = (
            build_snapshot_object_key(session_id) if object_key is None else object_key
        )
        await self._object_store.write_object(
            bucket=self._bucket,
            object_key=object_key,
            content_type=SNAPSHOT_CONTENT_TYPE,
            payload=json.dumps(payload, separators=(",", ":")).encode("utf-8"),
        )
        return PiWorkflowSnapshotRef(
            bucket=self._bucket,
            object_key=object_key,
            schema_version=schema_version,
        )

    async def read_steppable_snapshot(
        self, ref: PiWorkflowSnapshotRef
    ) -> PiSteppableSnapshotBundle:
        return PiSteppableSnapshotBundle.from_json_dict(await self.read_json(ref))

    async def write_steppable_snapshot(
        self, *, session_id: str, snapshot: dict[str, Any]
    ) -> PiWorkflowSnapshotRef:
        bundle = PiSteppableSnapshotBundle(snapshot=snapshot)
        return await self.write_json(
            session_id=session_id,
            payload=bundle.to_json_dict(),
            schema_version=bundle.schema_version,
        )

    async def read_snapshot(
        self, ref: PiWorkflowSnapshotRef
    ) -> PiWorkflowSnapshotBundle:
        return PiWorkflowSnapshotBundle.from_json_dict(await self.read_json(ref))

    async def write_snapshot(
        self, *, session_id: str, bundle: PiWorkflowSnapshotBundle
    ) -> PiWorkflowSnapshotRef:
        return await self.write_json(
            session_id=session_id,
            payload=bundle.to_json_dict(),
            schema_version=bundle.schema_version,
        )


def build_tool_input_object_key(
    session_id: str,
    tool_call_id: str,
    input_id: str | None = None,
) -> str:
    """Build the object key for full tool inputs stored outside Temporal."""
    return _build_tool_payload_object_key(
        session_id=session_id,
        tool_call_id=tool_call_id,
        payload_kind="tool-inputs",
        payload_id=input_id,
        payload_id_label="input_id",
    )


def build_tool_result_object_key(
    session_id: str,
    tool_call_id: str,
    result_id: str | None = None,
) -> str:
    """Build the object key for full tool results stored outside Temporal."""
    return _build_tool_payload_object_key(
        session_id=session_id,
        tool_call_id=tool_call_id,
        payload_kind="tool-results",
        payload_id=result_id,
        payload_id_label="result_id",
    )


def build_snapshot_object_key(session_id: str, snapshot_id: str | None = None) -> str:
    """Build the object key shape used by the TypeScript snapshot store."""
    normalized_session_id = _normalize_non_empty_path_part(session_id, "session_id")
    normalized_snapshot_id = (
        str(uuid4()) if snapshot_id is None else snapshot_id.strip()
    )
    if not normalized_snapshot_id:
        raise ValueError("snapshot_id must be non-empty.")
    return (
        f"session-runtimes/pi/{normalized_session_id}/snapshots/"
        f"{normalized_snapshot_id}.json"
    )


def _build_tool_payload_object_key(
    *,
    session_id: str,
    tool_call_id: str,
    payload_kind: str,
    payload_id: str | None,
    payload_id_label: str,
) -> str:
    normalized_session_id = _normalize_non_empty_path_part(session_id, "session_id")
    safe_tool_call_id = _safe_object_key_part(tool_call_id) or "tool-call"
    normalized_payload_id = str(uuid4()) if payload_id is None else payload_id.strip()
    if not normalized_payload_id:
        raise ValueError(f"{payload_id_label} must be non-empty.")
    return (
        f"session-runtimes/pi/{normalized_session_id}/{payload_kind}/"
        f"{safe_tool_call_id}/{normalized_payload_id}.json"
    )


def _normalize_non_empty_path_part(value: str, label: str) -> str:
    normalized = value.strip()
    if not normalized:
        raise ValueError(f"{label} must be non-empty.")
    if normalized.startswith("/") or any(
        part in {"", ".", ".."} for part in normalized.split("/")
    ):
        raise ValueError(f"Invalid {label} {value!r}.")
    return normalized


def _safe_object_key_part(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "_", value.strip())


def _validate_snapshot_object_key(object_key: str) -> str:
    normalized = object_key.strip()
    if not normalized:
        raise ValueError("snapshot object_key must be non-empty.")
    parts = normalized.split("/")
    if normalized.startswith("/") or any(part in {"", ".", ".."} for part in parts):
        raise ValueError(f"Invalid PI workflow snapshot path {object_key!r}.")
    return normalized
