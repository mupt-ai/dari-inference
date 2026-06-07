"""Prepare runtime custom-tool registrations from a pinned source bundle."""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from agent_host.contracts import (
    AgentManifest,
    CustomTool,
    RuntimeExternalCustomTool,
    RuntimeHostCustomTool,
)

from .storage.source_snapshots import extract_source_snapshot_archive


@dataclass(frozen=True, slots=True)
class RuntimeCustomToolRegistrations:
    """Host-executed and caller-executed custom tools for runtime bootstrap."""

    host_custom_tools: tuple[RuntimeHostCustomTool, ...] = ()
    external_custom_tools: tuple[RuntimeExternalCustomTool, ...] = ()


def build_runtime_custom_tool_registrations(
    *,
    source_archive_bytes: bytes | None,
    manifest: AgentManifest,
) -> RuntimeCustomToolRegistrations:
    """Return all custom-tool registrations, extracting the bundle only when needed."""
    host_tools = tuple(
        tool for tool in manifest.custom_tools if tool.execution_mode == "main"
    )
    external_tools = tuple(
        tool for tool in manifest.custom_tools if tool.execution_mode == "external"
    )
    if not host_tools and not external_tools:
        return RuntimeCustomToolRegistrations()

    if not _needs_extracted_source(host_tools, external_tools):
        return _build_registrations(None, host_tools, external_tools)
    if source_archive_bytes is None:
        raise RuntimeError(
            "File-backed custom tool schemas require the version to pin a source snapshot."
        )

    with TemporaryDirectory(prefix="agent-host-runtime-custom-tools-") as temp_dir:
        temp_root = Path(temp_dir)
        source_archive_path = temp_root / "source-bundle.tar.gz"
        source_archive_path.write_bytes(source_archive_bytes)
        extracted_root = temp_root / "source-bundle"
        extract_source_snapshot_archive(source_archive_path, extracted_root)

        return _build_registrations(extracted_root, host_tools, external_tools)


def _needs_extracted_source(
    host_tools: tuple[CustomTool, ...],
    external_tools: tuple[CustomTool, ...],
) -> bool:
    return any(tool.input_schema is not None for tool in host_tools) or any(
        tool.input_schema is not None or tool.output_schema is not None
        for tool in external_tools
    )


def _build_registrations(
    extracted_root: Path | None,
    host_tools: tuple[CustomTool, ...],
    external_tools: tuple[CustomTool, ...],
) -> RuntimeCustomToolRegistrations:
    return RuntimeCustomToolRegistrations(
        host_custom_tools=tuple(
            _build_host_registration(extracted_root, tool) for tool in host_tools
        ),
        external_custom_tools=tuple(
            _build_external_registration(extracted_root, tool)
            for tool in external_tools
        ),
    )


def _build_host_registration(
    extracted_root: Path | None,
    tool: CustomTool,
) -> RuntimeHostCustomTool:
    runtime = tool.runtime
    handler = tool.handler
    if runtime is None or handler is None:
        raise RuntimeError(
            f"Host-executed custom tool {tool.name!r} must declare runtime and handler."
        )
    return RuntimeHostCustomTool(
        name=tool.name,
        description=tool.description,
        input_schema_json=_tool_input_schema_json(
            extracted_root,
            tool,
            tool_kind="Host-executed custom tool",
        ),
        runtime=runtime,
        handler=handler,
        retries=tool.retries,
        retry_policy_json=(
            tool.retry_policy.to_dict() if tool.retry_policy is not None else None
        ),
        timeout_seconds=tool.timeout_seconds,
    )


def _build_external_registration(
    extracted_root: Path | None,
    tool: CustomTool,
) -> RuntimeExternalCustomTool:
    output_schema_json = tool.output_schema_json
    if output_schema_json is None and tool.output_schema is not None:
        if extracted_root is None:
            raise RuntimeError(
                f"External custom tool {tool.name!r} output schema "
                f"{tool.output_schema!r} requires the pinned source bundle."
            )
        output_schema_json = read_custom_tool_schema(
            extracted_root / tool.output_schema,
            tool_name=tool.name,
            schema_label="output schema",
            schema_path=tool.output_schema,
            tool_kind="External custom tool",
        )
    return RuntimeExternalCustomTool(
        name=tool.name,
        description=tool.description,
        input_schema_json=_tool_input_schema_json(
            extracted_root,
            tool,
            tool_kind="External custom tool",
        ),
        output_schema_json=output_schema_json,
        timeout_seconds=tool.timeout_seconds,
    )


def _tool_input_schema_json(
    extracted_root: Path | None,
    tool: CustomTool,
    *,
    tool_kind: str,
) -> dict:
    if tool.input_schema_json is not None:
        return tool.input_schema_json
    if tool.input_schema is None:
        raise RuntimeError(
            f"{tool_kind} {tool.name!r} did not declare an input schema."
        )
    if extracted_root is None:
        raise RuntimeError(
            f"{tool_kind} {tool.name!r} input schema {tool.input_schema!r} "
            "requires the pinned source bundle."
        )
    return read_custom_tool_schema(
        extracted_root / tool.input_schema,
        tool_name=tool.name,
        schema_label="input schema",
        schema_path=tool.input_schema,
        tool_kind=tool_kind,
    )


def read_custom_tool_schema(
    path: Path,
    *,
    tool_name: str,
    schema_label: str,
    schema_path: str,
    tool_kind: str,
) -> dict:
    if not path.is_file():
        raise RuntimeError(
            f"{tool_kind} {tool_name!r} {schema_label} {schema_path!r} "
            "was missing from the pinned bundle."
        )
    try:
        schema_json = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise RuntimeError(
            f"{tool_kind} {tool_name!r} {schema_label} {schema_path!r} "
            "did not contain valid JSON."
        ) from exc
    if not isinstance(schema_json, dict):
        raise RuntimeError(
            f"{tool_kind} {tool_name!r} {schema_label} {schema_path!r} "
            "must contain a JSON object."
        )
    return schema_json
