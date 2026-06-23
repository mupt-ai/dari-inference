from __future__ import annotations

import pytest
from pydantic import ValidationError

from agent_host.contracts import (
    AgentModelBackend,
    AgentModelBackendBody,
    AgentModelBackendPayload,
    AgentWebhookConfigPayload,
    CreateAgentPayload,
    PublishAgentVersionPayload,
    direct_model_backend,
    manifest_model_backend_from_object,
    model_backend_to_dict,
    read_model_backend,
    router_model_backend,
    write_model_backend,
)


def test_model_backend_defaults_and_round_trips_router_metadata() -> None:
    assert read_model_backend(None) == direct_model_backend()
    assert read_model_backend({"agent_host": {}}) == direct_model_backend()
    assert (
        read_model_backend({"agent_host": {"model_backend": {}}})
        == direct_model_backend()
    )
    assert (
        read_model_backend({"agent_host": {"model_backend": {"kind": "direct"}}})
        == direct_model_backend()
    )

    metadata = write_model_backend(
        {"existing": {"value": 1}, "agent_host": {"other": True}},
        router_model_backend(" rtr_123 "),
    )

    assert metadata == {
        "existing": {"value": 1},
        "agent_host": {
            "other": True,
            "model_backend": {"kind": "router", "router_id": "rtr_123"},
        },
    }
    assert read_model_backend(metadata) == router_model_backend("rtr_123")
    assert model_backend_to_dict(read_model_backend(metadata)) == {
        "kind": "router",
        "router_id": "rtr_123",
    }


def test_manifest_model_backend_accepts_concise_router_shape() -> None:
    assert manifest_model_backend_from_object(None) is None
    assert manifest_model_backend_from_object({"router_id": " rtr_123 "}) == (
        router_model_backend("rtr_123")
    )
    assert manifest_model_backend_from_object({"kind": "direct"}) == (
        direct_model_backend()
    )

    invalid_payloads = [
        "router",
        {},
        {"kind": "direct", "router_id": "rtr_123"},
        {"kind": "router"},
        {"kind": "other"},
        {"router_id": "rtr_123", "extra": True},
    ]
    for payload in invalid_payloads:
        with pytest.raises(ValueError):
            manifest_model_backend_from_object(payload)


def test_write_direct_backend_removes_only_model_backend_metadata() -> None:
    base_metadata = {
        "agent_host": {
            "other": True,
            "model_backend": {"kind": "router", "router_id": "rtr_123"},
        }
    }
    metadata = write_model_backend(base_metadata, direct_model_backend())

    assert metadata == {"agent_host": {"other": True}}
    assert write_model_backend(
        base_metadata,
        direct_model_backend(),
        include_direct=True,
    ) == {"agent_host": {"other": True, "model_backend": {"kind": "direct"}}}
    assert model_backend_to_dict(direct_model_backend()) == {"kind": "direct"}


def test_model_backend_rejects_invalid_shapes() -> None:
    with pytest.raises(ValueError, match="router_id must be non-empty"):
        router_model_backend(" ")
    with pytest.raises(ValueError, match="agent_host.model_backend.router_id"):
        read_model_backend({"agent_host": {"model_backend": {"kind": "router"}}})
    with pytest.raises(ValueError, match="kind must be 'direct' or 'router'"):
        read_model_backend({"agent_host": {"model_backend": {"kind": "other"}}})
    with pytest.raises(ValueError, match="router model backends require router_id"):
        write_model_backend(None, AgentModelBackend(kind="router"))
    with pytest.raises(ValueError, match="router model backends require router_id"):
        model_backend_to_dict(AgentModelBackend(kind="router"))


def test_agent_model_backend_api_payload_validation() -> None:
    assert AgentModelBackendPayload(kind="direct", router_id=None).router_id is None
    assert AgentModelBackendBody(kind="direct", router_id=None).router_id is None
    assert (
        AgentModelBackendPayload(kind="router", router_id=" rtr_123 ").router_id
        == "rtr_123"
    )
    assert (
        AgentModelBackendBody(kind="router", router_id="rtr_123").router_id == "rtr_123"
    )
    assert (
        AgentWebhookConfigPayload(
            webhook_url="https://hooks.example/tool", event_types=None
        ).event_types
        is None
    )

    invalid_payloads = [
        {"kind": "router"},
        {"kind": "direct", "router_id": "rtr_123"},
        {"kind": "router", "router_id": " "},
    ]
    for payload in invalid_payloads:
        with pytest.raises(ValidationError):
            AgentModelBackendPayload(**payload)
        with pytest.raises(ValidationError):
            AgentModelBackendBody(**payload)


def test_publish_payloads_reject_runtime_metadata() -> None:
    with pytest.raises(ValidationError):
        CreateAgentPayload(
            source_snapshot_id="src_123",
            runtime_metadata={"agent_host": {"model_backend": {"kind": "direct"}}},
        )
    with pytest.raises(ValidationError):
        PublishAgentVersionPayload(
            source_snapshot_id="src_123",
            runtime_metadata={"agent_host": {"model_backend": {"kind": "direct"}}},
        )
