from __future__ import annotations

import pytest
from pydantic import ValidationError

from agent_host.contracts import CreateAgentPayload, PublishAgentVersionPayload


@pytest.mark.parametrize(
    "payload_cls,payload",
    [
        (
            CreateAgentPayload,
            {
                "source_snapshot_id": "src_123",
                "runtime_metadata": {"agent_host": {"flue_runtime": {}}},
            },
        ),
        (
            PublishAgentVersionPayload,
            {
                "source_snapshot_id": "src_123",
                "runtime_metadata": {"agent_host": {"flue_runtime": {}}},
            },
        ),
    ],
)
def test_agent_publish_payloads_reject_runtime_metadata(payload_cls, payload) -> None:
    with pytest.raises(ValidationError, match="runtime_metadata"):
        payload_cls(**payload)
