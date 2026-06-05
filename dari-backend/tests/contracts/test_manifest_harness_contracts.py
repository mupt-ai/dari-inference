from __future__ import annotations

import pytest

from agent_host.contracts import (
    AgentManifest,
    CUSTOM_HARNESS_KINDS,
    MANAGED_HARNESS_KINDS,
    RuntimeCustomServerConfig,
    get_harness_definition,
)
from agent_host.contracts.manifest import (
    ManifestHarness,
    ManifestHarnessCustomRuntimeServer,
)


def test_custom_runtime_server_harness_validation_errors() -> None:
    for payload, match in [
        ("customRuntimeServer", "only supports 'pi'"),
        (1, "must be an object"),
        ({"kind": "pi", "protocol": "bad"}, "harness.protocol"),
        (
            {"kind": "pi", "protocol": "dari-runtime-v1", "customRuntimeServer": {}},
            "not supported for pi",
        ),
        (
            {
                "kind": "customRuntimeServer",
                "protocol": "dari-runtime-v1",
                "customRuntimeServer": {
                    "command": "python server.py",
                    "port": 8787,
                    "health_path": "health",
                    "advance_path": "/advance",
                },
            },
            "health_path",
        ),
        (
            {
                "kind": "customRuntimeServer",
                "protocol": "dari-runtime-v1",
                "customRuntimeServer": {
                    "command": "python server.py",
                    "port": 8787,
                    "health_path": "/health check",
                    "advance_path": "/advance",
                },
            },
            "health_path",
        ),
    ]:
        with pytest.raises(ValueError, match=match):
            ManifestHarness.from_object(payload)

    with pytest.raises(ValueError, match="port is required"):
        ManifestHarnessCustomRuntimeServer.from_object(
            {
                "command": "python server.py",
                "health_path": "/health",
                "advance_path": "/advance",
            },
            label="harness.customRuntimeServer",
        )


def test_harness_definitions_separate_managed_and_custom_families() -> None:
    assert MANAGED_HARNESS_KINDS == ("pi",)
    assert CUSTOM_HARNESS_KINDS == ("customRuntimeServer",)

    pi = get_harness_definition("pi")
    assert pi is not None
    assert pi.is_managed
    assert pi.requires_llm
    assert not pi.requires_custom_runtime_server

    custom = get_harness_definition("customRuntimeServer")
    assert custom is not None
    assert custom.is_custom
    assert not custom.requires_llm
    assert custom.requires_custom_runtime_server


def test_agent_manifest_accepts_pi_harness_string_shorthand() -> None:
    manifest = AgentManifest.from_mapping(
        {
            "name": "support-agent",
            "harness": "pi",
            "instructions": {"system": "prompts/system.md"},
            "llm": {"model": "openai/gpt-5.5"},
            "built_in_tools": [],
            "custom_tools": [],
        }
    )

    assert manifest.harness is not None
    assert manifest.harness.kind == "pi"
    assert manifest.harness.protocol == "dari-runtime-v1"
    assert manifest.harness.custom_runtime_server is None
    assert manifest.to_dict()["harness"] == {
        "kind": "pi",
        "protocol": "dari-runtime-v1",
    }


def test_agent_manifest_accepts_custom_runtime_server_harness() -> None:
    manifest = AgentManifest.from_mapping(
        {
            "name": "support-agent",
            "harness": {
                "kind": "customRuntimeServer",
                "protocol": "dari-runtime-v1",
                "customRuntimeServer": {
                    "command": "python3 custom_runtime_server.py",
                    "port": 8787,
                    "health_path": "/health",
                    "advance_path": "/runtime/advance",
                },
            },
            "instructions": {"system": "prompts/system.md"},
            "llm": {"model": "openai/gpt-5.5"},
            "built_in_tools": [],
            "custom_tools": [],
        }
    )

    assert manifest.harness is not None
    assert manifest.harness.kind == "customRuntimeServer"
    assert manifest.harness.custom_runtime_server is not None
    assert manifest.harness.custom_runtime_server.command == (
        "python3 custom_runtime_server.py"
    )
    assert manifest.to_dict()["harness"] == {
        "kind": "customRuntimeServer",
        "protocol": "dari-runtime-v1",
        "customRuntimeServer": {
            "command": "python3 custom_runtime_server.py",
            "port": 8787,
            "health_path": "/health",
            "advance_path": "/runtime/advance",
        },
    }


def test_custom_runtime_server_to_runtime_config_round_trips_fields() -> None:
    manifest = AgentManifest.from_mapping(
        {
            "name": "support-agent",
            "harness": {
                "kind": "customRuntimeServer",
                "protocol": "dari-runtime-v1",
                "customRuntimeServer": {
                    "command": "python3 custom_runtime_server.py",
                    "port": 8787,
                    "health_path": "/health",
                    "advance_path": "/runtime/advance",
                },
            },
            "instructions": {"system": "prompts/system.md"},
            "llm": {"model": "openai/gpt-5.5"},
            "built_in_tools": [],
            "custom_tools": [],
        }
    )

    assert manifest.harness is not None
    assert manifest.harness.custom_runtime_server is not None
    assert manifest.harness.custom_runtime_server.to_runtime_config() == (
        RuntimeCustomServerConfig(
            command="python3 custom_runtime_server.py",
            port=8787,
            health_path="/health",
            advance_path="/runtime/advance",
        )
    )
