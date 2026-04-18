from __future__ import annotations

import pytest

from agent_host.execution import (
    ManagedRuntimeConfig,
    ManagedToolProfile,
    build_managed_runtime_manifest,
    parse_managed_runtime_config,
)


def test_parse_managed_runtime_config_defaults_when_not_configured() -> None:
    assert parse_managed_runtime_config(None) == ManagedRuntimeConfig()
    assert parse_managed_runtime_config({}) == ManagedRuntimeConfig()


def test_parse_managed_runtime_config_loads_files_and_tool_profile() -> None:
    parsed = parse_managed_runtime_config(
        {
            "agent_host": {
                "execution_backend": "sandbox",
                "managed_resources": {
                    "files": [
                        {"path": "AGENTS.md", "content": "# Instructions\n"},
                        {
                            "path": "skills/review/SKILL.md",
                            "content": "---\nname: review\ndescription: Review code changes.\n---\n",
                        },
                    ],
                    "tool_profile": {
                        "builtin_tools": ["read", "bash", "read"],
                    },
                    "system_prompt": "You are the managed runtime prompt.",
                },
            }
        }
    )

    assert parsed.execution_backend == "sandbox"
    assert [resource.relative_path for resource in parsed.resource_files] == [
        "AGENTS.md",
        "skills/review/SKILL.md",
    ]
    assert parsed.tool_profile == ManagedToolProfile(builtin_tools=("read", "bash"))
    assert parsed.system_prompt == "You are the managed runtime prompt."


@pytest.mark.parametrize(
    "runtime_metadata,error_fragment",
    [
        (
            {
                "agent_host": {
                    "managed_resources": {"files": [{"path": "../bad", "content": ""}]}
                }
            },
            "must not contain '.' or '..' segments",
        ),
        (
            {
                "agent_host": {
                    "managed_resources": {
                        "tool_profile": {"builtin_tools": ["shellshock"]}
                    }
                }
            },
            "unsupported tool",
        ),
        (
            {
                "agent_host": {
                    "managed_resources": {
                        "system_prompt": {"text": "bad"},
                    }
                }
            },
            "system_prompt must be a string",
        ),
        (
            {"agent_host": {"execution_backend": "sidecar"}},
            "must be 'sandbox' or 'worker'",
        ),
    ],
)
def test_parse_managed_runtime_config_rejects_invalid_values(
    runtime_metadata: dict[str, object],
    error_fragment: str,
) -> None:
    with pytest.raises(RuntimeError, match=error_fragment):
        parse_managed_runtime_config(runtime_metadata)


def test_build_managed_runtime_manifest_serializes_tool_profile() -> None:
    manifest = build_managed_runtime_manifest(
        ManagedRuntimeConfig(
            execution_backend="sandbox",
            tool_profile=ManagedToolProfile(builtin_tools=("read", "bash")),
            system_prompt="You are the managed runtime prompt.",
        )
    )

    assert manifest == {
        "executionBackend": "sandbox",
        "toolProfile": {"builtinTools": ["read", "bash"]},
        "systemPrompt": "You are the managed runtime prompt.",
    }


def test_parse_then_build_preserves_non_default_tool_profile() -> None:
    parsed = parse_managed_runtime_config(
        {
            "agent_host": {
                "managed_resources": {
                    "tool_profile": {
                        "builtin_tools": ["grep", "ls", "find"],
                    },
                },
            }
        }
    )

    assert parsed.tool_profile == ManagedToolProfile(
        builtin_tools=("grep", "ls", "find")
    )
    assert build_managed_runtime_manifest(parsed) == {
        "executionBackend": "sandbox",
        "toolProfile": {"builtinTools": ["grep", "ls", "find"]},
    }
