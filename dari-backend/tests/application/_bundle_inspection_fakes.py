"""Shared builders for bundle-inspection helper tests."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import agent_host.application.bundle_inspection as bundle_inspection


def root_tool(
    *,
    name: str = "repo_search",
    kind: str = "main",
    path: str | None = "tools/repo_search",
    runtime: str | None = "typescript",
    handler: str | None = "tools/repo_search/tool.ts:handler",
    description: str | None = "Search the repository.",
    retries: int | None = None,
    retry_policy: bundle_inspection.ManifestRetryPolicy | None = None,
    timeout_seconds: int | None = None,
) -> bundle_inspection.RootToolOverride:
    return bundle_inspection.RootToolOverride(
        name=name,
        kind=kind,  # type: ignore[arg-type]
        path=path,
        runtime=runtime,  # type: ignore[arg-type]
        handler=handler,
        description=description,
        retries=retries,
        retry_policy=retry_policy,
        timeout_seconds=timeout_seconds,
    )


def discovered_tool(
    source_path: str,
    *,
    source_name: str = "repo_search",
) -> bundle_inspection.DiscoveredTool:
    return bundle_inspection.DiscoveredTool(
        source_name=source_name,
        source_path=source_path,
        description="Search the repository.",
        input_schema="tools/repo_search/input.schema.json",
        input_schema_json=None,
        output_schema=None,
        output_schema_json=None,
        runtime="typescript",
        handler="tools/repo_search/tool.ts:handler",
    )


def write_code_first_metadata(root: Path, payload: Any) -> None:
    metadata_dir = root / ".dari"
    metadata_dir.mkdir(exist_ok=True)
    text = payload if isinstance(payload, str) else json.dumps(payload)
    (metadata_dir / "code-first-tools.json").write_text(text, encoding="utf-8")


def write_legacy_tool(
    root: Path,
    *,
    content: str,
    input_schema: str = '{"type":"object"}\n',
    output_schema: str | None = None,
    handler_name: str = "handler.ts",
) -> Path:
    tool_dir = root / "tools" / "repo_search"
    tool_dir.mkdir(parents=True, exist_ok=True)
    (tool_dir / "tool.yml").write_text(content, encoding="utf-8")
    (tool_dir / "input.schema.json").write_text(input_schema, encoding="utf-8")
    if output_schema is not None:
        (tool_dir / "output.schema.json").write_text(output_schema, encoding="utf-8")
    (tool_dir / handler_name).write_text(
        "export function handler(input: unknown) { return input; }\n",
        encoding="utf-8",
    )
    return tool_dir
