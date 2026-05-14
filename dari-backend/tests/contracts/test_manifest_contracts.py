from __future__ import annotations

import pytest

from agent_host.contracts import AgentManifest

_DEFAULT_LLM_RETRY_POLICY = {
    "maximum_attempts": 3,
    "initial_interval_seconds": 1,
    "backoff_coefficient": 2.0,
    "maximum_interval_seconds": 30,
}


def test_agent_manifest_allows_omitted_sandbox_dockerfile() -> None:
    manifest = AgentManifest.from_mapping(
        {
            "name": "support-agent",
            "harness": "pi",
            "instructions": {"system": "prompts/system.md"},
            "llm": {"model": "openai/gpt-5.5"},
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


def test_agent_manifest_rejects_custom_tool_name_reserved_for_builtin() -> None:
    with pytest.raises(ValueError) as excinfo:
        AgentManifest.from_mapping(
            {
                "name": "support-agent",
                "harness": "pi",
                "instructions": {"system": "prompts/system.md"},
                "llm": {"model": "openai/gpt-5.5"},
                "built_in_tools": [],
                "custom_tools": [
                    {
                        "name": "read",
                        "source_name": "repo_read",
                        "source_path": "tools/repo_read",
                        "description": "Read repository data.",
                        "input_schema": "tools/repo_read/input.schema.json",
                        "execution_mode": "external",
                    }
                ],
            }
        )

    assert "reserved" in str(excinfo.value)


def test_agent_manifest_normalizes_default_llm_retry_policy() -> None:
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

    assert manifest.to_dict()["llm"] == {
        "model": "openai/gpt-5.5",
        "retry_policy": _DEFAULT_LLM_RETRY_POLICY,
    }


def test_agent_manifest_merges_llm_retry_policy_with_defaults() -> None:
    manifest = AgentManifest.from_mapping(
        {
            "name": "support-agent",
            "harness": "pi",
            "instructions": {"system": "prompts/system.md"},
            "llm": {
                "model": "openai/gpt-5.5",
                "retry_policy": {
                    "maximum_attempts": 5,
                    "backoff_coefficient": 1,
                },
            },
            "built_in_tools": [],
            "custom_tools": [],
        }
    )

    assert manifest.to_dict()["llm"]["retry_policy"] == {
        **_DEFAULT_LLM_RETRY_POLICY,
        "maximum_attempts": 5,
        "backoff_coefficient": 1.0,
    }


def test_agent_manifest_accepts_selectable_llm_options() -> None:
    manifest = AgentManifest.from_mapping(
        {
            "name": "support-agent",
            "harness": "pi",
            "instructions": {"system": "prompts/system.md"},
            "llm": {
                "default": "fast",
                "options": {
                    "fast": {"provider": "openrouter", "model": "openai/gpt-5.5"},
                    "claude": {"provider": "anthropic", "model": "claude-sonnet-4-5"},
                    "compatible": {
                        "model": "custom-model",
                        "base_url": "https://llm.example.com/v1",
                        "api_key_secret": "CUSTOM_LLM_API_KEY",
                    },
                },
            },
            "built_in_tools": [],
            "custom_tools": [],
        }
    )

    assert manifest.llm is not None
    assert manifest.llm.resolve_option(None).id == "fast"
    assert manifest.llm.resolve_option("claude").provider == "anthropic"
    assert (
        manifest.llm.resolve_option("compatible").base_url
        == "https://llm.example.com/v1"
    )


def test_agent_manifest_allows_custom_llm_endpoint_without_key_secret() -> None:
    manifest = AgentManifest.from_mapping(
        {
            "name": "support-agent",
            "harness": "pi",
            "instructions": {"system": "prompts/system.md"},
            "llm": {
                "default": "compatible",
                "options": {
                    "compatible": {
                        "model": "custom-model",
                        "base_url": "https://llm.example.com/v1",
                    },
                },
            },
            "built_in_tools": [],
            "custom_tools": [],
        }
    )

    assert manifest.llm is not None
    assert manifest.llm.resolve_option("compatible").api_key_secret is None


@pytest.mark.parametrize(
    ("retry_policy", "error"),
    [
        (
            {"maximum_attempts": 11},
            "Manifest llm.retry_policy.maximum_attempts must be between 1 and 10.",
        ),
        (
            {"initial_interval_seconds": 0},
            "Manifest llm.retry_policy.initial_interval_seconds must be between 1 and 300.",
        ),
        (
            {"backoff_coefficient": "2"},
            "Manifest llm.retry_policy.backoff_coefficient must be a number.",
        ),
        (
            {"maximum_interval_seconds": 1, "initial_interval_seconds": 2},
            "Manifest llm.retry_policy.maximum_interval_seconds must be greater than or equal to llm.retry_policy.initial_interval_seconds.",
        ),
    ],
)
def test_agent_manifest_validates_llm_retry_policy(
    retry_policy: dict[str, object],
    error: str,
) -> None:
    with pytest.raises(ValueError, match=error):
        AgentManifest.from_mapping(
            {
                "name": "support-agent",
                "harness": "pi",
                "instructions": {"system": "prompts/system.md"},
                "llm": {
                    "model": "openai/gpt-5.5",
                    "retry_policy": retry_policy,
                },
                "built_in_tools": [],
                "custom_tools": [],
            }
        )


def test_agent_manifest_merges_custom_tool_retry_policy_with_defaults() -> None:
    manifest = AgentManifest.from_mapping(
        {
            "name": "support-agent",
            "harness": "pi",
            "instructions": {"system": "prompts/system.md"},
            "llm": {"model": "openai/gpt-5.5"},
            "built_in_tools": [],
            "custom_tools": [
                {
                    "name": "repo_search",
                    "source_name": "repo_search",
                    "source_path": "tools/repo_search",
                    "description": "Search the repository.",
                    "input_schema": "tools/repo_search/input.schema.json",
                    "runtime": "typescript",
                    "handler": "tools/repo_search/handler.ts:main",
                    "execution_mode": "main",
                    "retry_policy": {
                        "maximum_attempts": 5,
                        "backoff_coefficient": 1,
                    },
                }
            ],
        }
    )

    assert manifest.to_dict()["custom_tools"][0]["retry_policy"] == {
        **_DEFAULT_LLM_RETRY_POLICY,
        "maximum_attempts": 5,
        "backoff_coefficient": 1.0,
    }


def test_agent_manifest_rejects_custom_tool_retries_and_retry_policy_together() -> None:
    with pytest.raises(
        ValueError,
        match=r"Manifest custom_tools\[0\] must not set both retries and retry_policy.",
    ):
        AgentManifest.from_mapping(
            {
                "name": "support-agent",
                "harness": "pi",
                "instructions": {"system": "prompts/system.md"},
                "llm": {"model": "openai/gpt-5.5"},
                "built_in_tools": [],
                "custom_tools": [
                    {
                        "name": "repo_search",
                        "source_name": "repo_search",
                        "source_path": "tools/repo_search",
                        "description": "Search the repository.",
                        "input_schema": "tools/repo_search/input.schema.json",
                        "runtime": "typescript",
                        "handler": "tools/repo_search/handler.ts:main",
                        "execution_mode": "main",
                        "retries": 2,
                        "retry_policy": {"maximum_attempts": 3},
                    }
                ],
            }
        )


def test_agent_manifest_round_trips_sandbox_fields() -> None:
    manifest = AgentManifest.from_mapping(
        {
            "name": "support-agent",
            "harness": "pi",
            "instructions": {"system": "prompts/system.md"},
            "llm": {"model": "openai/gpt-5.5"},
            "built_in_tools": [],
            "custom_tools": [],
            "sandbox": {
                "provider": "e2b",
                "provider_api_key_secret": "E2B_API_KEY",
                "dockerfile": "Dockerfile",
                "env": {"APP_ENV": "production"},
                "secrets": ["INTERNAL_API_TOKEN"],
                "resources": {"cpu": 4, "memory_mb": 8192},
                "internet_access": True,
                "storage_mount_path": "/workspace",
                "storage_binding": "workspace",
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
        "internet_access": True,
        "storage_mount_path": "/workspace",
        "storage_binding": "workspace",
    }


def test_agent_manifest_rejects_unsupported_storage_mount_path() -> None:
    with pytest.raises(
        ValueError,
        match="Manifest sandbox.storage_mount_path must be '/workspace'",
    ):
        AgentManifest.from_mapping(
            {
                "name": "support-agent",
                "harness": "pi",
                "instructions": {"system": "prompts/system.md"},
                "llm": {"model": "openai/gpt-5.5"},
                "built_in_tools": [],
                "custom_tools": [],
                "sandbox": {
                    "provider": "e2b",
                    "storage_mount_path": "/tmp/customer",
                },
            }
        )


def test_agent_manifest_round_trips_normalized_skill_fields() -> None:
    manifest = AgentManifest.from_mapping(
        {
            "name": "support-agent",
            "harness": "pi",
            "instructions": {"system": "prompts/system.md"},
            "llm": {"model": "openai/gpt-5.5"},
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
                "llm": {"model": "openai/gpt-5.5"},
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


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("runtime", {"dockerfile": "Dockerfile"}),
        ("env", {"APP_ENV": "production"}),
        ("secrets", ["INTERNAL_API_TOKEN"]),
    ],
)
def test_agent_manifest_rejects_removed_top_level_fields(
    field: str, value: object
) -> None:
    with pytest.raises(
        ValueError,
        match=f"Manifest manifest contains unsupported fields: '{field}'",
    ):
        AgentManifest.from_mapping(
            {
                "name": "support-agent",
                "harness": "pi",
                "instructions": {"system": "prompts/system.md"},
                "llm": {"model": "openai/gpt-5.5"},
                field: value,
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
                "llm": {"model": "openai/gpt-5.5"},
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
                "llm": {"model": "openai/gpt-5.5"},
                "built_in_tools": [],
                "custom_tools": [],
                "sandbox": {
                    "provider": "e2b",
                    "provider_api_key_secret": "E2B_API_KEY",
                    "resources": {"cpu": 0},
                },
            }
        )


def test_agent_manifest_accepts_non_default_sandbox_dockerfile_path() -> None:
    manifest = AgentManifest.from_mapping(
        {
            "name": "support-agent",
            "harness": "pi",
            "instructions": {"system": "prompts/system.md"},
            "llm": {"model": "openai/gpt-5.5"},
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
                "llm": {"model": "openai/gpt-5.5"},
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
                "llm": {"model": "openai/gpt-5.5"},
                "built_in_tools": [],
                "custom_tools": [],
                "sandbox": {
                    "provider": "e2b",
                    "provider_api_key_secret": "E2B_API_KEY",
                    "dockerfile": "/etc/Dockerfile",
                },
            }
        )


def test_from_stored_object_rejects_legacy_top_level_runtime() -> None:
    with pytest.raises(
        ValueError,
        match="contains unsupported fields: 'runtime'",
    ):
        AgentManifest.from_stored_object(
            {
                "name": "support-agent",
                "harness": "pi",
                "instructions": {"system": "prompts/system.md"},
                "llm": {"model": "openai/gpt-5.5"},
                "runtime": {"dockerfile": "Dockerfile"},
                "built_in_tools": [],
                "custom_tools": [],
                "sandbox": {
                    "provider": "e2b",
                    "provider_api_key_secret": "E2B_API_KEY",
                },
            }
        )
