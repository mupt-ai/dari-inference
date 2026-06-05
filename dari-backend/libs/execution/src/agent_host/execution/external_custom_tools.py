"""Prepare external custom-tool registrations from a pinned source bundle."""

from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from agent_host.contracts import AgentManifest, RuntimeExternalCustomTool

from .storage.source_snapshots import extract_source_snapshot_archive


def build_external_custom_tools(
    *,
    source_archive_bytes: bytes,
    manifest: AgentManifest,
) -> tuple[RuntimeExternalCustomTool, ...]:
    """Return the Pi registration payload for manifest-declared external tools."""
    external_tools = tuple(
        tool for tool in manifest.custom_tools if tool.execution_mode == "external"
    )
    if not external_tools:
        return ()

    with TemporaryDirectory(prefix="agent-host-external-custom-tools-") as temp_dir:
        temp_root = Path(temp_dir)
        source_archive_path = temp_root / "source-bundle.tar.gz"
        source_archive_path.write_bytes(source_archive_bytes)
        extracted_root = temp_root / "source-bundle"
        extract_source_snapshot_archive(source_archive_path, extracted_root)

        registrations: list[RuntimeExternalCustomTool] = []
        for tool in external_tools:
            if tool.input_schema_json is not None:
                input_schema_json = tool.input_schema_json
            else:
                if tool.input_schema is None:
                    raise RuntimeError(
                        f"External custom tool {tool.name!r} did not declare an input schema."
                    )
                input_schema_json = _read_schema(
                    extracted_root / tool.input_schema,
                    tool_name=tool.name,
                    schema_label="input schema",
                    schema_path=tool.input_schema,
                )
            output_schema_json = tool.output_schema_json
            if output_schema_json is None and tool.output_schema is not None:
                output_schema_json = _read_schema(
                    extracted_root / tool.output_schema,
                    tool_name=tool.name,
                    schema_label="output schema",
                    schema_path=tool.output_schema,
                )
            registrations.append(
                RuntimeExternalCustomTool(
                    name=tool.name,
                    description=tool.description,
                    input_schema_json=input_schema_json,
                    output_schema_json=output_schema_json,
                    timeout_seconds=tool.timeout_seconds,
                )
            )
        return tuple(registrations)


def _read_schema(
    path: Path,
    *,
    tool_name: str,
    schema_label: str,
    schema_path: str,
) -> dict:
    if not path.is_file():
        raise RuntimeError(
            f"External custom tool {tool_name!r} {schema_label} {schema_path!r} "
            "was missing from the pinned bundle."
        )
    try:
        schema_json = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise RuntimeError(
            f"External custom tool {tool_name!r} {schema_label} {schema_path!r} "
            "did not contain valid JSON."
        ) from exc
    if not isinstance(schema_json, dict):
        raise RuntimeError(
            f"External custom tool {tool_name!r} {schema_label} {schema_path!r} "
            "must contain a JSON object."
        )
    return schema_json
