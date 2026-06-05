"""Prepare managed custom-tool registrations from a pinned source bundle."""

from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from agent_host.contracts import AgentManifest, RuntimeManagedCustomTool

from .storage.source_snapshots import extract_source_snapshot_archive


def build_managed_custom_tools(
    *,
    source_archive_bytes: bytes,
    manifest: AgentManifest,
) -> tuple[RuntimeManagedCustomTool, ...]:
    """Return the Pi registration payload for manifest-declared main tools."""
    main_tools = tuple(
        tool for tool in manifest.custom_tools if tool.execution_mode == "main"
    )
    if not main_tools:
        return ()

    with TemporaryDirectory(prefix="agent-host-managed-custom-tools-") as temp_dir:
        temp_root = Path(temp_dir)
        source_archive_path = temp_root / "source-bundle.tar.gz"
        source_archive_path.write_bytes(source_archive_bytes)
        extracted_root = temp_root / "source-bundle"
        extract_source_snapshot_archive(source_archive_path, extracted_root)

        registrations: list[RuntimeManagedCustomTool] = []
        for tool in main_tools:
            if tool.input_schema_json is not None:
                input_schema_json = tool.input_schema_json
            else:
                if tool.input_schema is None:
                    raise RuntimeError(
                        f"Managed custom tool {tool.name!r} did not declare an input schema."
                    )
                input_schema_path = extracted_root / tool.input_schema
                if not input_schema_path.is_file():
                    raise RuntimeError(
                        "Managed custom tool "
                        f"{tool.name!r} input schema {tool.input_schema!r} "
                        "was missing from the pinned bundle."
                    )
                try:
                    input_schema_json = json.loads(
                        input_schema_path.read_text(encoding="utf-8")
                    )
                except json.JSONDecodeError as exc:
                    raise RuntimeError(
                        "Managed custom tool "
                        f"{tool.name!r} input schema {tool.input_schema!r} "
                        "did not contain valid JSON."
                    ) from exc
                if not isinstance(input_schema_json, dict):
                    raise RuntimeError(
                        "Managed custom tool "
                        f"{tool.name!r} input schema {tool.input_schema!r} "
                        "must contain a JSON object."
                    )
            registrations.append(
                RuntimeManagedCustomTool(
                    name=tool.name,
                    description=tool.description,
                    input_schema_json=input_schema_json,
                    runtime=tool.runtime,
                    handler=tool.handler,
                    retries=tool.retries,
                    retry_policy_json=(
                        tool.retry_policy.to_dict()
                        if tool.retry_policy is not None
                        else None
                    ),
                    timeout_seconds=tool.timeout_seconds,
                )
            )
        return tuple(registrations)
