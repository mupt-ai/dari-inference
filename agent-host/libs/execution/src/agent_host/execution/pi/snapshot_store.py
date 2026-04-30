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

from agent_host.contracts import PiWorkflowSnapshotRef

from ..storage.object_store import ObjectStore

SNAPSHOT_SCHEMA_VERSION = 1
SNAPSHOT_CONTENT_TYPE = "application/json"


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
        environment = _require_dict(payload, "environment")
        session_log = _require_dict(payload, "sessionLog")
        workflow_state = _require_dict(payload, "workflowState")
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

    async def read_snapshot(
        self, ref: PiWorkflowSnapshotRef
    ) -> PiWorkflowSnapshotBundle:
        bucket = ref.bucket or self._bucket
        chunks = [
            chunk
            async for chunk in self._object_store.read_object_chunks(
                bucket=bucket,
                object_key=_validate_snapshot_object_key(ref.object_key),
            )
        ]
        payload = b"".join(chunks).decode("utf-8")
        return PiWorkflowSnapshotBundle.from_json_dict(json.loads(payload))

    async def write_snapshot(
        self, *, session_id: str, bundle: PiWorkflowSnapshotBundle
    ) -> PiWorkflowSnapshotRef:
        object_key = build_snapshot_object_key(session_id)
        await self._object_store.write_object(
            bucket=self._bucket,
            object_key=object_key,
            content_type=SNAPSHOT_CONTENT_TYPE,
            payload=json.dumps(bundle.to_json_dict(), separators=(",", ":")).encode(
                "utf-8"
            ),
        )
        return PiWorkflowSnapshotRef(
            bucket=self._bucket,
            object_key=object_key,
            schema_version=bundle.schema_version,
        )


def build_snapshot_object_key(session_id: str, snapshot_id: str | None = None) -> str:
    """Build the object key shape used by the TypeScript snapshot store."""
    normalized_session_id = session_id.strip()
    if not normalized_session_id:
        raise ValueError("session_id must be non-empty.")
    normalized_snapshot_id = (
        str(uuid4()) if snapshot_id is None else snapshot_id.strip()
    )
    if not normalized_snapshot_id:
        raise ValueError("snapshot_id must be non-empty.")
    return (
        f"session-runtimes/pi/{normalized_session_id}/snapshots/"
        f"{normalized_snapshot_id}.json"
    )


def _require_dict(payload: dict[str, Any], key: str) -> dict[str, Any]:
    value = payload.get(key)
    if not isinstance(value, dict):
        raise ValueError(f"PI workflow snapshot {key} must be a JSON object.")
    return value


def _validate_snapshot_object_key(object_key: str) -> str:
    normalized = object_key.strip()
    if not normalized:
        raise ValueError("snapshot object_key must be non-empty.")
    parts = normalized.split("/")
    if normalized.startswith("/") or any(part in {"", ".", ".."} for part in parts):
        raise ValueError(f"Invalid PI workflow snapshot path {object_key!r}.")
    return normalized
