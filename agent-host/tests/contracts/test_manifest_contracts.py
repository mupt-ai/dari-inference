from __future__ import annotations

import pytest

from agent_host.contracts import AgentManifest


def test_agent_manifest_allows_omitted_sandbox_dockerfile() -> None:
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

    assert manifest.sandbox is not None
    assert manifest.sandbox.dockerfile is None


def test_agent_manifest_round_trips_sandbox_fields() -> None:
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
                "dockerfile": "Dockerfile",
                "env": {"APP_ENV": "production"},
                "secrets": ["INTERNAL_API_TOKEN"],
                "resources": {"cpu": 4, "memory_mb": 8192},
            },
        }
    )

    assert manifest.to_dict()["sandbox"] == {
        "provider": "e2b",
        "provider_api_key_secret": "E2B_API_KEY",
        "dockerfile": "Dockerfile",
        "env": {"APP_ENV": "production"},
        "secrets": ["INTERNAL_API_TOKEN"],
        "resources": {"cpu": 4, "memory_mb": 8192},
    }


def test_agent_manifest_round_trips_normalized_skill_fields() -> None:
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
                "dockerfile": "Dockerfile",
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
                "built_in_tools": [],
                "custom_tools": [],
                "sandbox": {
                    "provider": "e2b",
                    "provider_api_key_secret": "E2B_API_KEY",
                    "dockerfile": "Dockerfile",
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


def test_agent_manifest_rejects_top_level_runtime() -> None:
    with pytest.raises(
        ValueError,
        match="top-level 'runtime' is no longer supported",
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
            }
        )


def test_agent_manifest_rejects_top_level_env() -> None:
    with pytest.raises(
        ValueError,
        match="top-level 'env' is no longer supported",
    ):
        AgentManifest.from_mapping(
            {
                "name": "support-agent",
                "harness": "pi",
                "instructions": {"system": "prompts/system.md"},
                "env": {"APP_ENV": "production"},
                "built_in_tools": [],
                "custom_tools": [],
                "sandbox": {
                    "provider": "e2b",
                    "provider_api_key_secret": "E2B_API_KEY",
                },
            }
        )


def test_agent_manifest_rejects_top_level_secrets() -> None:
    with pytest.raises(
        ValueError,
        match="top-level 'secrets' is no longer supported",
    ):
        AgentManifest.from_mapping(
            {
                "name": "support-agent",
                "harness": "pi",
                "instructions": {"system": "prompts/system.md"},
                "secrets": ["INTERNAL_API_TOKEN"],
                "built_in_tools": [],
                "custom_tools": [],
                "sandbox": {
                    "provider": "e2b",
                    "provider_api_key_secret": "E2B_API_KEY",
                },
            }
        )


def test_agent_manifest_rejects_unknown_resources_field() -> None:
    with pytest.raises(
        ValueError,
        match="Manifest sandbox.resources contains unsupported fields: 'disk_mb'",
    ):
        AgentManifest.from_mapping(
            {
                "name": "support-agent",
                "harness": "pi",
                "instructions": {"system": "prompts/system.md"},
                "built_in_tools": [],
                "custom_tools": [],
                "sandbox": {
                    "provider": "e2b",
                    "provider_api_key_secret": "E2B_API_KEY",
                    "resources": {"cpu": 2, "disk_mb": 8192},
                },
            }
        )


def test_agent_manifest_rejects_non_positive_resource_cpu() -> None:
    with pytest.raises(
        ValueError,
        match="Manifest sandbox.resources.cpu must be a positive integer",
    ):
        AgentManifest.from_mapping(
            {
                "name": "support-agent",
                "harness": "pi",
                "instructions": {"system": "prompts/system.md"},
                "built_in_tools": [],
                "custom_tools": [],
                "sandbox": {
                    "provider": "e2b",
                    "provider_api_key_secret": "E2B_API_KEY",
                    "resources": {"cpu": 0},
                },
            }
        )


def test_agent_manifest_rejects_sandbox_env_openai_api_key_when_llm_set() -> None:
    with pytest.raises(
        ValueError,
        match="sandbox.env must not set 'OPENAI_API_KEY'",
    ):
        AgentManifest.from_mapping(
            {
                "name": "support-agent",
                "harness": "pi",
                "instructions": {"system": "prompts/system.md"},
                "built_in_tools": [],
                "custom_tools": [],
                "sandbox": {
                    "provider": "e2b",
                    "provider_api_key_secret": "E2B_API_KEY",
                    "env": {"OPENAI_API_KEY": "should-be-secret"},
                },
                "llm": {
                    "model": "anthropic/claude-sonnet-4.6",
                    "base_url": "https://openrouter.ai/api/v1",
                    "api_key_secret": "OPENROUTER_API_KEY",
                },
            }
        )


def test_agent_manifest_rejects_llm_api_key_in_sandbox_secrets() -> None:
    with pytest.raises(
        ValueError,
        match="llm.api_key_secret must not also appear in sandbox.secrets",
    ):
        AgentManifest.from_mapping(
            {
                "name": "support-agent",
                "harness": "pi",
                "instructions": {"system": "prompts/system.md"},
                "built_in_tools": [],
                "custom_tools": [],
                "sandbox": {
                    "provider": "e2b",
                    "provider_api_key_secret": "E2B_API_KEY",
                    "secrets": ["OPENROUTER_API_KEY"],
                },
                "llm": {
                    "model": "anthropic/claude-sonnet-4.6",
                    "base_url": "https://openrouter.ai/api/v1",
                    "api_key_secret": "OPENROUTER_API_KEY",
                },
            }
        )


def test_agent_manifest_rejects_sandbox_provider_secret_in_sandbox_secrets() -> None:
    with pytest.raises(
        ValueError,
        match="sandbox.provider_api_key_secret must not also appear in sandbox.secrets",
    ):
        AgentManifest.from_mapping(
            {
                "name": "support-agent",
                "harness": "pi",
                "instructions": {"system": "prompts/system.md"},
                "built_in_tools": [],
                "custom_tools": [],
                "sandbox": {
                    "provider": "e2b",
                    "provider_api_key_secret": "E2B_API_KEY",
                    "secrets": ["E2B_API_KEY"],
                },
            }
        )


def test_agent_manifest_accepts_non_default_sandbox_dockerfile_path() -> None:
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
                "dockerfile": "docker/Dockerfile.prod",
            },
        }
    )

    assert manifest.sandbox is not None
    assert manifest.sandbox.dockerfile == "docker/Dockerfile.prod"


def test_agent_manifest_rejects_sandbox_dockerfile_escaping_bundle() -> None:
    with pytest.raises(
        ValueError,
        match="sandbox.dockerfile must not contain",
    ):
        AgentManifest.from_mapping(
            {
                "name": "support-agent",
                "harness": "pi",
                "instructions": {"system": "prompts/system.md"},
                "built_in_tools": [],
                "custom_tools": [],
                "sandbox": {
                    "provider": "e2b",
                    "provider_api_key_secret": "E2B_API_KEY",
                    "dockerfile": "../outside/Dockerfile",
                },
            }
        )


def test_agent_manifest_rejects_absolute_sandbox_dockerfile_path() -> None:
    with pytest.raises(
        ValueError,
        match="sandbox.dockerfile must be a relative path",
    ):
        AgentManifest.from_mapping(
            {
                "name": "support-agent",
                "harness": "pi",
                "instructions": {"system": "prompts/system.md"},
                "built_in_tools": [],
                "custom_tools": [],
                "sandbox": {
                    "provider": "e2b",
                    "provider_api_key_secret": "E2B_API_KEY",
                    "dockerfile": "/etc/Dockerfile",
                },
            }
        )


def test_agent_manifest_rejects_sandbox_env_secret_overlap() -> None:
    with pytest.raises(
        ValueError,
        match="sandbox secret names must not overlap sandbox env keys",
    ):
        AgentManifest.from_mapping(
            {
                "name": "support-agent",
                "harness": "pi",
                "instructions": {"system": "prompts/system.md"},
                "built_in_tools": [],
                "custom_tools": [],
                "sandbox": {
                    "provider": "e2b",
                    "provider_api_key_secret": "E2B_API_KEY",
                    "env": {"INTERNAL_API_TOKEN": "literal"},
                    "secrets": ["INTERNAL_API_TOKEN"],
                },
            }
        )


def test_from_stored_object_rejects_legacy_top_level_runtime() -> None:
    with pytest.raises(
        ValueError,
        match="top-level 'runtime' is no longer supported",
    ):
        AgentManifest.from_stored_object(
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
            }
        )
