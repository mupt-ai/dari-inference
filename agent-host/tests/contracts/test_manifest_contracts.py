from __future__ import annotations

import pytest

from agent_host.contracts import AgentManifest


def test_agent_manifest_allows_omitted_runtime_block() -> None:
    manifest = AgentManifest.from_mapping(
        {
            "name": "support-agent",
            "harness": "pi",
            "instructions": {"system": "prompts/system.md"},
            "built_in_tools": [],
            "custom_tools": [],
            "sandbox": {
                "provider": "e2b",
                "provider_api_key_secret": "E2B_API_KEY",
            },
        }
    )

    assert manifest.runtime is None or manifest.runtime.dockerfile is None


def test_agent_manifest_round_trips_normalized_skill_fields() -> None:
    manifest = AgentManifest.from_mapping(
        {
            "name": "support-agent",
            "harness": "pi",
            "instructions": {"system": "prompts/system.md"},
            "runtime": {"dockerfile": "Dockerfile"},
            "built_in_tools": [],
            "custom_tools": [],
            "sandbox": {
                "provider": "e2b",
                "provider_api_key_secret": "E2B_API_KEY",
            },
            "skills": [
                {
                    "name": "review",
                    "source_path": "skills/review",
                    "skill_file": "skills/review/SKILL.md",
                    "description": "Review code changes.",
                    "disable_model_invocation": True,
                }
            ],
        }
    )

    assert manifest.to_dict()["skills"] == [
        {
            "name": "review",
            "source_path": "skills/review",
            "skill_file": "skills/review/SKILL.md",
            "description": "Review code changes.",
            "disable_model_invocation": True,
        }
    ]


@pytest.mark.parametrize(
    "unsupported_field",
    ["license", "compatibility", "metadata", "allowed_tools"],
)
def test_agent_manifest_rejects_removed_speculative_skill_fields(
    unsupported_field: str,
) -> None:
    with pytest.raises(
        ValueError,
        match=f"Manifest skills\\[0\\] contains unsupported fields: '{unsupported_field}'\\.",
    ):
        AgentManifest.from_mapping(
            {
                "name": "support-agent",
                "harness": "pi",
                "instructions": {"system": "prompts/system.md"},
                "runtime": {"dockerfile": "Dockerfile"},
                "built_in_tools": [],
                "custom_tools": [],
                "sandbox": {
                    "provider": "e2b",
                    "provider_api_key_secret": "E2B_API_KEY",
                },
                "skills": [
                    {
                        "name": "review",
                        "source_path": "skills/review",
                        "skill_file": "skills/review/SKILL.md",
                        "description": "Review code changes.",
                        unsupported_field: (
                            {}
                            if unsupported_field in {"compatibility", "metadata"}
                            else ["read"]
                            if unsupported_field == "allowed_tools"
                            else "value"
                        ),
                    }
                ],
            }
        )
