"""Managed runtime resource configuration for Agent Host."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any, Literal

DEFAULT_MANAGED_BUILTIN_TOOLS = ("read", "bash", "edit", "write")
SUPPORTED_MANAGED_BUILTIN_TOOLS = frozenset(
    {"read", "bash", "edit", "write", "grep", "find", "ls"}
)


@dataclass(frozen=True, slots=True)
class ManagedResourceFile:
    """One immutable managed runtime file materialized into the sandbox."""

    relative_path: str
    content: str


@dataclass(frozen=True, slots=True)
class ManagedToolProfile:
    """Explicit built-in tool selection for the managed Pi runtime."""

    builtin_tools: tuple[str, ...] = DEFAULT_MANAGED_BUILTIN_TOOLS


@dataclass(frozen=True, slots=True)
class ManagedRuntimeConfig:
    """Agent Host-owned runtime config consumed by the managed Pi harness."""

    execution_backend: Literal["sandbox", "worker"] = "sandbox"
    resource_files: tuple[ManagedResourceFile, ...] = ()
    tool_profile: ManagedToolProfile = ManagedToolProfile()
    system_prompt: str | None = None


def parse_managed_runtime_config(
    runtime_metadata_json: Mapping[str, Any] | None,
) -> ManagedRuntimeConfig:
    """Parse Agent Host-managed runtime metadata from one published version."""
    if runtime_metadata_json is None:
        return ManagedRuntimeConfig()

    raw_agent_host = runtime_metadata_json.get("agent_host")
    if raw_agent_host is None:
        return ManagedRuntimeConfig()
    if not isinstance(raw_agent_host, Mapping):
        raise RuntimeError("runtime_metadata.agent_host must be an object.")

    execution_backend = _parse_execution_backend(
        raw_agent_host.get("execution_backend")
    )
    raw_resources = raw_agent_host.get("managed_resources")
    if raw_resources is None:
        return ManagedRuntimeConfig(execution_backend=execution_backend)
    if not isinstance(raw_resources, Mapping):
        raise RuntimeError(
            "runtime_metadata.agent_host.managed_resources must be an object."
        )

    resource_files = _parse_resource_files(raw_resources.get("files"))
    tool_profile = _parse_tool_profile(raw_resources.get("tool_profile"))
    system_prompt = _parse_system_prompt(raw_resources.get("system_prompt"))
    return ManagedRuntimeConfig(
        execution_backend=execution_backend,
        resource_files=resource_files,
        tool_profile=tool_profile,
        system_prompt=system_prompt,
    )


def build_managed_runtime_manifest(
    config: ManagedRuntimeConfig,
) -> dict[str, object]:
    """Serialize the runtime config written into the sandbox resource root."""
    manifest: dict[str, object] = {
        "executionBackend": config.execution_backend,
        "toolProfile": {
            "builtinTools": list(config.tool_profile.builtin_tools),
        },
    }
    if config.system_prompt is not None:
        manifest["systemPrompt"] = config.system_prompt
    return manifest


def _parse_execution_backend(value: object) -> Literal["sandbox", "worker"]:
    if value is None:
        return "sandbox"
    if value in {"sandbox", "worker"}:
        return value
    raise RuntimeError(
        "runtime_metadata.agent_host.execution_backend must be 'sandbox' or 'worker'."
    )


def _parse_resource_files(value: object) -> tuple[ManagedResourceFile, ...]:
    if value is None:
        return ()
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes, bytearray)):
        raise RuntimeError(
            "runtime_metadata.agent_host.managed_resources.files must be a list."
        )

    parsed: list[ManagedResourceFile] = []
    seen_paths: set[str] = set()
    for item in value:
        if not isinstance(item, Mapping):
            raise RuntimeError(
                "runtime_metadata.agent_host.managed_resources.files entries must be objects."
            )
        raw_path = item.get("path")
        raw_content = item.get("content")
        if not isinstance(raw_path, str) or not raw_path.strip():
            raise RuntimeError(
                "runtime_metadata.agent_host.managed_resources.files entries must have a non-empty string path."
            )
        if not isinstance(raw_content, str):
            raise RuntimeError(
                "runtime_metadata.agent_host.managed_resources.files entries must have string content."
            )

        relative_path = _normalize_relative_path(raw_path)
        if relative_path in seen_paths:
            raise RuntimeError(
                "runtime_metadata.agent_host.managed_resources.files declares a duplicate path: "
                f"{relative_path!r}."
            )
        seen_paths.add(relative_path)
        parsed.append(
            ManagedResourceFile(
                relative_path=relative_path,
                content=raw_content,
            )
        )
    return tuple(parsed)


def _parse_tool_profile(value: object) -> ManagedToolProfile:
    if value is None:
        return ManagedToolProfile()
    if not isinstance(value, Mapping):
        raise RuntimeError(
            "runtime_metadata.agent_host.managed_resources.tool_profile must be an object."
        )

    raw_builtin_tools = value.get("builtin_tools")
    if raw_builtin_tools is None:
        return ManagedToolProfile()
    if not isinstance(raw_builtin_tools, Sequence) or isinstance(
        raw_builtin_tools, (str, bytes, bytearray)
    ):
        raise RuntimeError(
            "runtime_metadata.agent_host.managed_resources.tool_profile.builtin_tools must be a list."
        )

    parsed_tools: list[str] = []
    seen: set[str] = set()
    for item in raw_builtin_tools:
        if not isinstance(item, str):
            raise RuntimeError(
                "runtime_metadata.agent_host.managed_resources.tool_profile.builtin_tools entries must be strings."
            )
        tool_name = item.strip()
        if not tool_name:
            raise RuntimeError(
                "runtime_metadata.agent_host.managed_resources.tool_profile.builtin_tools entries must not be empty."
            )
        if tool_name not in SUPPORTED_MANAGED_BUILTIN_TOOLS:
            raise RuntimeError(
                "runtime_metadata.agent_host.managed_resources.tool_profile.builtin_tools "
                f"contains unsupported tool {tool_name!r}."
            )
        if tool_name in seen:
            continue
        seen.add(tool_name)
        parsed_tools.append(tool_name)

    if not parsed_tools:
        raise RuntimeError(
            "runtime_metadata.agent_host.managed_resources.tool_profile.builtin_tools must not be empty."
        )
    return ManagedToolProfile(builtin_tools=tuple(parsed_tools))


def _parse_system_prompt(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise RuntimeError(
            "runtime_metadata.agent_host.managed_resources.system_prompt must be a string."
        )
    return value


def _normalize_relative_path(raw_path: str) -> str:
    candidate = PurePosixPath(raw_path.strip())
    if candidate.is_absolute():
        raise RuntimeError(
            "runtime_metadata.agent_host.managed_resources.files paths must be relative."
        )
    parts = candidate.parts
    if not parts:
        raise RuntimeError(
            "runtime_metadata.agent_host.managed_resources.files paths must not be empty."
        )
    if any(part in {"", ".", ".."} for part in parts):
        raise RuntimeError(
            "runtime_metadata.agent_host.managed_resources.files paths must not contain '.' or '..' segments."
        )
    return str(candidate)
