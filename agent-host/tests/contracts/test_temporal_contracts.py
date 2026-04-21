from __future__ import annotations

from typing import get_type_hints

from agent_host.contracts.temporal import (
    PiWorkflowSnapshotRef,
    PreparedSessionExecution,
)


def test_prepared_session_execution_snapshot_ref_type_hint_resolves() -> None:
    assert get_type_hints(PreparedSessionExecution)["snapshot_ref"] == (
        PiWorkflowSnapshotRef | None
    )
