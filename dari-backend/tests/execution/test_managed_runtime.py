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


def test_parse_managed_runtime_config_loads_agents_md_and_tool_profile() -> None:
    parsed = parse_managed_runtime_config(
        {
            "agent_host": {
                "execution_backend": "sandbox",
                "managed_resources": {
                    "agents_md": "# Project conventions\nBe kind.\n",
                    "tool_profile": {
                        "builtin_tools": ["read", "bash", "read"],
                    },
                    "system_prompt": "You are the managed runtime prompt.",
                },
            }
        }
    )

    assert parsed.execution_backend == "sandbox"
    assert parsed.agents_md == "# Project conventions\nBe kind.\n"
    assert parsed.tool_profile == ManagedToolProfile(builtin_tools=("read", "bash"))
    assert parsed.system_prompt == "You are the managed runtime prompt."


def test_parse_managed_runtime_config_handles_worker_backend_and_extensions() -> None:
    parsed = parse_managed_runtime_config(
        {
            "agent_host": {
                "execution_backend": "worker",
                "managed_resources": {
                    "tool_profile": {},
                    "extensions": [" review ", "deploy", "review"],
                },
            }
        }
    )

    assert parsed.execution_backend == "worker"
    assert parsed.tool_profile == ManagedToolProfile()
    assert parsed.extension_names == ("review", "deploy")
    assert build_managed_runtime_manifest(parsed) == {
        "executionBackend": "worker",
        "toolProfile": {"builtinTools": ["read", "bash", "edit", "write"]},
        "extensions": ["review", "deploy"],
    }


@pytest.mark.parametrize(
    "runtime_metadata,error_fragment",
    [
        ({"agent_host": "bad"}, "agent_host must be an object"),
        (
            {"agent_host": {"managed_resources": "bad"}},
            "managed_resources must be an object",
        ),
        (
            {
                "agent_host": {
                    "managed_resources": {
                        "tool_profile": "bad",
                    }
                }
            },
            "tool_profile must be an object",
        ),
        (
            {
                "agent_host": {
                    "managed_resources": {
                        "tool_profile": {"builtin_tools": "read"}
                    }
                }
            },
            "builtin_tools must be a list",
        ),
        (
            {
                "agent_host": {
                    "managed_resources": {
                        "tool_profile": {"builtin_tools": [123]}
                    }
                }
            },
            "entries must be strings",
        ),
        (
            {
                "agent_host": {
                    "managed_resources": {
                        "tool_profile": {"builtin_tools": [" "]}
                    }
                }
            },
            "entries must not be empty",
        ),
        (
            {
                "agent_host": {
                    "managed_resources": {
                        "extensions": "review",
                    }
                }
            },
            "extensions must be a list",
        ),
        (
            {
                "agent_host": {
                    "managed_resources": {
                        "extensions": [""],
                    }
                }
            },
            "extensions entries must be non-empty strings",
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
            {
                "agent_host": {
                    "managed_resources": {
                        "agents_md": {"text": "bad"},
                    }
                }
            },
            "agents_md must be a string",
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


def test_build_managed_runtime_manifest_serializes_tool_profile_and_agents_md() -> None:
    manifest = build_managed_runtime_manifest(
        ManagedRuntimeConfig(
            execution_backend="sandbox",
            tool_profile=ManagedToolProfile(builtin_tools=("read", "bash")),
            system_prompt="You are the managed runtime prompt.",
            agents_md="# Conventions\n",
        )
    )

    assert manifest == {
        "executionBackend": "sandbox",
        "toolProfile": {"builtinTools": ["read", "bash"]},
        "systemPrompt": "You are the managed runtime prompt.",
        "agentsMd": "# Conventions\n",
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
