from __future__ import annotations

import pytest

from agent_host.contracts import AgentManifest, ManifestHarness
from agent_host.contracts.harnesses import (
    CUSTOM_HARNESS_KINDS,
    HARNESS_DEFINITIONS,
    MANAGED_HARNESS_KINDS,
    SUPPORTED_HARNESS_KINDS,
    get_harness_definition,
    require_harness_definition,
)


def test_only_flue_harness_is_supported() -> None:
    assert SUPPORTED_HARNESS_KINDS == ("flue",)
    assert CUSTOM_HARNESS_KINDS == ("flue",)
    assert MANAGED_HARNESS_KINDS == ()
    assert [definition.kind for definition in HARNESS_DEFINITIONS] == ["flue"]

    flue = get_harness_definition("flue")
    assert flue is not None
    assert flue.requires_llm is False
    assert flue.requires_runtime_server is False
    assert flue.default_builtin_tools is False
    assert get_harness_definition("pi") is None
    assert get_harness_definition("customRuntimeServer") is None


def test_require_harness_definition_rejects_legacy_kinds() -> None:
    with pytest.raises(ValueError, match="'flue'"):
        require_harness_definition("pi")
    with pytest.raises(ValueError, match="'flue'"):
        require_harness_definition("customRuntimeServer")


def test_agent_manifest_accepts_flue_harness() -> None:
    manifest = AgentManifest.from_mapping(
        {
            "name": "support-agent",
            "harness": "flue",
            "built_in_tools": [],
            "custom_tools": [],
            "skills": [],
        }
    )

    assert manifest.harness == ManifestHarness(kind="flue", protocol="dari-runtime-v1")
    assert manifest.llm is None


def test_agent_manifest_rejects_legacy_harnesses() -> None:
    for kind in ("pi", "customRuntimeServer"):
        with pytest.raises(ValueError, match="only supports 'flue'"):
            AgentManifest.from_mapping(
                {
                    "name": "support-agent",
                    "harness": kind,
                    "built_in_tools": [],
                    "custom_tools": [],
                    "skills": [],
                }
            )
