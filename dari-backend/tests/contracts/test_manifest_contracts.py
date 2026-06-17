from __future__ import annotations

from typing import Any

import pytest

import agent_host.contracts.manifest as manifest_contracts
from agent_host.contracts import AgentManifest, router_model_backend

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
                    "fast": {
                        "provider": "baseten",
                        "model": "deepseek-ai/DeepSeek-V4-Pro",
                    },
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


def _custom_tool_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "name": "repo_search",
        "source_name": "repo_search",
        "source_path": "tools/repo_search",
        "description": "Search the repository.",
        "input_schema": "tools/repo_search/input.schema.json",
        "execution_mode": "external",
    }
    payload.update(overrides)
    return payload


def _skill(**overrides: Any) -> manifest_contracts.BundleSkill:
    payload: dict[str, Any] = {
        "name": "review",
        "source_path": "skills/review",
        "skill_file": "skills/review/SKILL.md",
        "description": "Review code changes.",
    }
    payload.update(overrides)
    return manifest_contracts.BundleSkill.from_object(payload, label="skills[0]")


def _extension(**overrides: Any) -> manifest_contracts.BundleExtension:
    payload: dict[str, Any] = {
        "name": "guardrails",
        "source_path": "extensions/guardrails",
    }
    payload.update(overrides)
    return manifest_contracts.BundleExtension.from_object(
        payload, label="extensions[0]"
    )


def test_manifest_low_level_instruction_retry_and_llm_validation() -> None:
    with pytest.raises(ValueError, match="instructions must be a mapping"):
        manifest_contracts.BundleInstructions.from_object("instructions")

    with pytest.raises(ValueError, match="retry must be a mapping"):
        manifest_contracts.ManifestRetryPolicy.from_object("retry", label="retry")

    with pytest.raises(ValueError, match="llm.option must be a mapping"):
        manifest_contracts.ManifestLlmOption.from_object(
            "option",
            option_id="fast",
            label="llm.option",
        )

    with pytest.raises(ValueError, match="provider must be one of"):
        manifest_contracts.ManifestLlmOption.from_object(
            {"provider": "unsupported", "model": "openai/gpt-5.5"},
            option_id="fast",
            label="llm.option",
        )

    option = manifest_contracts.ManifestLlmOption.from_object(
        {
            "provider": "Baseten",
            "model": "deepseek-ai/DeepSeek-V4-Pro",
            "base_url": "https://inference.baseten.co/v1",
            "api_key_secret": "BASETEN_API_KEY",
        },
        option_id="fast",
        label="llm.option",
    )
    assert option.to_dict()["provider"] == "baseten"

    with pytest.raises(ValueError, match="llm must be a mapping"):
        manifest_contracts.ManifestLlm.from_object("llm")
    with pytest.raises(ValueError, match="non-empty mapping"):
        manifest_contracts.ManifestLlm.from_object({"default": "fast", "options": {}})
    with pytest.raises(ValueError, match="must not mix"):
        manifest_contracts.ManifestLlm.from_object(
            {
                "model": "openai/gpt-5.5",
                "default": "fast",
                "options": {"fast": {"model": "openai/gpt-5.5"}},
            }
        )
    with pytest.raises(ValueError, match="duplicate id"):
        manifest_contracts.ManifestLlm.from_object(
            {
                "default": "fast",
                "options": {
                    "fast": {"model": "openai/gpt-5.5"},
                    " fast ": {"model": "openai/gpt-5.5"},
                },
            }
        )
    with pytest.raises(ValueError, match="must reference a key"):
        manifest_contracts.ManifestLlm.from_object(
            {
                "default": "missing",
                "options": {"fast": {"model": "openai/gpt-5.5"}},
            }
        )

    llm = manifest_contracts.ManifestLlm.from_object(
        {
            "default": "fast",
            "options": {
                "fast": {
                    "provider": "baseten",
                    "model": "deepseek-ai/DeepSeek-V4-Pro",
                    "base_url": "https://inference.baseten.co/v1",
                    "api_key_secret": "BASETEN_API_KEY",
                }
            },
        }
    )
    assert llm is not None
    assert llm.model == "deepseek-ai/DeepSeek-V4-Pro"
    assert llm.provider == "baseten"
    assert llm.base_url == "https://inference.baseten.co/v1"
    assert llm.api_key_secret == "BASETEN_API_KEY"
    assert llm.retry_policy.maximum_attempts == 3
    with pytest.raises(ValueError, match="Unknown llm_id"):
        llm.resolve_option("missing")

    for value in (None, "", "bad id!"):
        with pytest.raises(ValueError):
            manifest_contracts._normalize_llm_id(value, label="llm_id")


def test_manifest_sandbox_component_validation_and_serialization() -> None:
    with pytest.raises(ValueError, match="resources must be a mapping"):
        manifest_contracts.ManifestSandboxResources.from_object("resources")
    assert manifest_contracts.ManifestSandboxResources.from_object({}) is None
    assert manifest_contracts.ManifestSandboxResources(memory_mb=2048).to_dict() == {
        "memory_mb": 2048
    }

    with pytest.raises(ValueError, match="runtimes must be a mapping"):
        manifest_contracts.ManifestSandboxRuntimes.from_object("runtimes")
    assert manifest_contracts.ManifestSandboxRuntimes.from_object({}) is None
    assert manifest_contracts.ManifestSandboxRuntimes(
        node="20", python="3.13", go="1.23"
    ).to_dict() == {"node": "20", "python": "3.13", "go": "1.23"}

    with pytest.raises(ValueError, match="packages must be a mapping"):
        manifest_contracts.ManifestSandboxPackages.from_object("packages")
    assert manifest_contracts.ManifestSandboxPackages.from_object({}) is None
    assert manifest_contracts.ManifestSandboxPackages().to_dict() == {}
    with pytest.raises(ValueError, match="must be a list"):
        manifest_contracts._string_list("apt", label="sandbox.packages.apt")

    with pytest.raises(ValueError, match="setup must be a mapping"):
        manifest_contracts.ManifestSandboxSetup.from_object("setup")
    assert manifest_contracts.ManifestSandboxSetup.from_object(None) is None
    assert manifest_contracts.ManifestSandboxSetup.from_object(
        {"script": "scripts/setup.sh"}
    ).to_dict() == {"script": "scripts/setup.sh"}

    with pytest.raises(ValueError, match="sandbox must be a mapping"):
        manifest_contracts.ManifestSandbox.from_object("sandbox")
    with pytest.raises(ValueError, match="provider must be one of"):
        manifest_contracts.ManifestSandbox.from_object({"provider": "unknown"})
    with pytest.raises(ValueError, match="cannot be combined"):
        manifest_contracts.ManifestSandbox.from_object(
            {
                "provider": "e2b",
                "dockerfile": "Dockerfile",
                "runtimes": {"node": "20"},
            }
        )

    sandbox = manifest_contracts.ManifestSandbox.from_object(
        {
            "provider": "e2b",
            "packages": {"apt": ["ripgrep"]},
            "setup": {"script": "scripts/setup.sh"},
        }
    )
    assert sandbox is not None
    assert sandbox.to_dict()["packages"] == {"apt": ["ripgrep"]}
    assert sandbox.to_dict()["setup"] == {"script": "scripts/setup.sh"}


def test_manifest_tool_validation_and_serialization_branches() -> None:
    with pytest.raises(ValueError, match="built_in_tools\\[0\\] must be an object"):
        manifest_contracts.BuiltInTool.from_object("read", label="built_in_tools[0]")
    with pytest.raises(ValueError, match="execution_mode must be 'main'"):
        manifest_contracts.BuiltInTool.from_object(
            {"name": "read", "execution_mode": "external"},
            label="built_in_tools[0]",
        )

    with pytest.raises(ValueError, match="custom_tools\\[0\\] must be an object"):
        manifest_contracts.CustomTool.from_object("tool", label="custom_tools[0]")
    with pytest.raises(ValueError, match="source_path must point under tools"):
        manifest_contracts.CustomTool.from_object(
            _custom_tool_payload(source_path="lib/repo_search"),
            label="custom_tools[0]",
        )
    with pytest.raises(ValueError, match="must set input_schema or input_schema_json"):
        manifest_contracts.CustomTool.from_object(
            _custom_tool_payload(input_schema=None),
            label="custom_tools[0]",
        )
    with pytest.raises(ValueError, match="must not set both input_schema"):
        manifest_contracts.CustomTool.from_object(
            _custom_tool_payload(input_schema_json={"type": "object"}),
            label="custom_tools[0]",
        )
    with pytest.raises(ValueError, match="output_schema and output_schema_json"):
        manifest_contracts.CustomTool.from_object(
            _custom_tool_payload(
                output_schema="tools/repo_search/output.schema.json",
                output_schema_json={"type": "object"},
            ),
            label="custom_tools[0]",
        )
    with pytest.raises(ValueError, match="execution_mode must be one of"):
        manifest_contracts.CustomTool.from_object(
            _custom_tool_payload(execution_mode="sidecar"),
            label="custom_tools[0]",
        )
    with pytest.raises(ValueError, match="runtime must be one of"):
        manifest_contracts.CustomTool.from_object(
            _custom_tool_payload(
                execution_mode="main",
                runtime="ruby",
                handler="tools/repo_search/handler.ts:main",
            ),
            label="custom_tools[0]",
        )
    with pytest.raises(ValueError, match="runtime is not allowed"):
        manifest_contracts.CustomTool.from_object(
            _custom_tool_payload(runtime="typescript"),
            label="custom_tools[0]",
        )
    with pytest.raises(ValueError, match="handler is not allowed"):
        manifest_contracts.CustomTool.from_object(
            _custom_tool_payload(handler="tools/repo_search/handler.ts:main"),
            label="custom_tools[0]",
        )
    with pytest.raises(ValueError, match="retries is not allowed"):
        manifest_contracts._parse_custom_tool_retry_config(
            {"retries": 2},
            label="custom_tools[0]",
            execution_mode="external",
        )
    with pytest.raises(ValueError, match="retry_policy is not allowed"):
        manifest_contracts._parse_custom_tool_retry_config(
            {"retry_policy": {}},
            label="custom_tools[0]",
            execution_mode="external",
        )

    with pytest.raises(ValueError, match="execution_mode must be one of"):
        manifest_contracts.CustomTool.from_object(
            _custom_tool_payload(execution_mode="client"),
            label="custom_tools[0]",
        )

    main_tool = manifest_contracts.CustomTool.from_object(
        _custom_tool_payload(
            input_schema_json={"type": "object"},
            input_schema=None,
            output_schema="tools/repo_search/output.schema.json",
            execution_mode="main",
            runtime="typescript",
            handler="tools/repo_search/handler.ts:main",
            retries=2,
            timeout_seconds=30,
        ),
        label="custom_tools[0]",
    )
    assert main_tool.to_dict() == {
        "name": "repo_search",
        "source_name": "repo_search",
        "source_path": "tools/repo_search",
        "description": "Search the repository.",
        "execution_mode": "main",
        "input_schema_json": {"type": "object"},
        "runtime": "typescript",
        "handler": "tools/repo_search/handler.ts:main",
        "output_schema": "tools/repo_search/output.schema.json",
        "retries": 2,
        "timeout_seconds": 30,
    }


def test_manifest_skill_extension_and_duplicate_branches() -> None:
    with pytest.raises(ValueError, match="skills\\[0\\] must be an object"):
        manifest_contracts.BundleSkill.from_object("skill", label="skills[0]")
    with pytest.raises(ValueError, match="source_path must point under skills"):
        _skill(source_path="lib/review")
    with pytest.raises(ValueError, match="skill_file must point to SKILL.md"):
        _skill(skill_file="skills/review/README.md")

    with pytest.raises(ValueError, match="extensions\\[0\\] must be an object"):
        manifest_contracts.BundleExtension.from_object(
            "extension", label="extensions[0]"
        )
    with pytest.raises(ValueError, match="source_path must be extensions"):
        _extension(source_path="extensions/not-guardrails")
    assert _extension().to_dict() == {
        "name": "guardrails",
        "source_path": "extensions/guardrails",
    }

    with pytest.raises(ValueError, match="Manifest must be a mapping"):
        AgentManifest.from_object("manifest")
    with pytest.raises(ValueError, match="Manifest must be a mapping"):
        AgentManifest.from_stored_object("manifest")
    with pytest.raises(ValueError, match="harness.kind must be one of"):
        AgentManifest.from_mapping(
            {
                "name": "support-agent",
                "harness": {
                    "kind": "other",
                    "protocol": "dari-runtime-v1",
                },
                "instructions": {"system": "prompts/system.md"},
                "llm": {"model": "openai/gpt-5.5"},
                "built_in_tools": [],
                "custom_tools": [],
            }
        )
    router_manifest = AgentManifest.from_mapping(
        {
            "name": "support-agent",
            "harness": "pi",
            "instructions": {"system": "prompts/system.md"},
            "model_backend": {"router_id": " rtr_123 "},
            "built_in_tools": [],
            "custom_tools": [],
        }
    )
    assert router_manifest.llm is None
    assert router_manifest.model_backend == router_model_backend("rtr_123")
    assert router_manifest.to_dict()["model_backend"] == {
        "kind": "router",
        "router_id": "rtr_123",
    }

    with pytest.raises(ValueError, match="llm block is required"):
        AgentManifest.from_mapping(
            {
                "name": "support-agent",
                "harness": "pi",
                "instructions": {"system": "prompts/system.md"},
                "built_in_tools": [],
                "custom_tools": [],
            }
        )
    custom_runtime_manifest = AgentManifest.from_mapping(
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
            "built_in_tools": [],
            "custom_tools": [],
        }
    )
    assert custom_runtime_manifest.llm is None
    with pytest.raises(ValueError, match="built_in_tools is required"):
        manifest_contracts._parse_built_in_tools(None)
    with pytest.raises(ValueError, match="built_in_tools must be a list"):
        manifest_contracts._parse_built_in_tools("read")
    with pytest.raises(ValueError, match="custom_tools is required"):
        manifest_contracts._parse_custom_tools(None)
    with pytest.raises(ValueError, match="custom_tools must be a list"):
        manifest_contracts._parse_custom_tools("tool")
    with pytest.raises(ValueError, match="skills must be a list"):
        manifest_contracts._parse_skills("skill")
    with pytest.raises(ValueError, match="extensions must be a list"):
        manifest_contracts._parse_extensions("extension")

    custom_tool = manifest_contracts.CustomTool.from_object(
        _custom_tool_payload(), label="custom_tools[0]"
    )
    duplicate_tool = manifest_contracts.CustomTool.from_object(
        _custom_tool_payload(name="repo_search_two"), label="custom_tools[1]"
    )
    with pytest.raises(ValueError, match="duplicate tool name"):
        manifest_contracts._reject_duplicate_tool_names((), (custom_tool, custom_tool))
    with pytest.raises(ValueError, match="duplicate custom tool source_path"):
        manifest_contracts._reject_duplicate_custom_tool_paths(
            (custom_tool, duplicate_tool)
        )

    with pytest.raises(ValueError, match="duplicate skill name"):
        manifest_contracts._reject_duplicate_skill_names((_skill(), _skill()))
    with pytest.raises(ValueError, match="duplicate skill source_path"):
        manifest_contracts._reject_duplicate_skill_paths(
            (_skill(name="review"), _skill(name="deploy"))
        )
    with pytest.raises(ValueError, match="duplicate extension name"):
        manifest_contracts._reject_duplicate_extension_names(
            (_extension(), _extension())
        )
    with pytest.raises(ValueError, match="duplicate extension source_path"):
        manifest_contracts._reject_duplicate_extension_paths(
            (
                _extension(name="guardrails"),
                manifest_contracts.BundleExtension(
                    name="other",
                    source_path="extensions/guardrails",
                ),
            )
        )

    with pytest.raises(ValueError, match="JSON Schema object"):
        manifest_contracts._parse_json_schema_object("schema", label="schema")
    with pytest.raises(ValueError, match="invalid JSON Schema"):
        manifest_contracts._parse_json_schema_object(
            {"type": "not-a-json-schema-type"},
            label="schema",
        )
    with pytest.raises(ValueError, match="must point inside"):
        manifest_contracts._ensure_descends_from_source_path(
            "tools/other/schema.json",
            source_path="tools/repo_search",
            label="schema",
        )
    with pytest.raises(ValueError, match="must point to a file inside"):
        manifest_contracts._ensure_descends_from_source_path(
            "tools/repo_search",
            source_path="tools/repo_search",
            label="schema",
        )
    with pytest.raises(
        ValueError, match="must be a '<module-or-path>:<export>' string"
    ):
        manifest_contracts._normalize_handler_reference(
            None,
            label="handler",
            source_path="tools/repo_search",
        )
    with pytest.raises(
        ValueError, match="must be a '<module-or-path>:<export>' reference"
    ):
        manifest_contracts._normalize_handler_reference(
            "handler.ts",
            label="handler",
            source_path="tools/repo_search",
        )
