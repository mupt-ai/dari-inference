from __future__ import annotations

from pathlib import Path

import pytest

import agent_host.application.bundle_inspection as bundle_inspection
from agent_host.application.errors import ManifestValidationError


def test_load_bundle_rejects_missing_instruction_block(tmp_path: Path) -> None:
    (tmp_path / "dari.yml").write_text(
        "\n".join(
            [
                "name: support-agent",
                "harness: pi",
                "llm:",
                "  model: openai/gpt-5.5",
                "built_in_tools: []",
                "custom_tools: []",
            ]
        ),
        encoding="utf-8",
    )

    with pytest.raises(
        ManifestValidationError, match="instructions: field is required"
    ):
        bundle_inspection.load_bundle_details_from_directory(tmp_path)


def test_load_custom_runtime_bundle_allows_missing_llm(tmp_path: Path) -> None:
    (tmp_path / "prompts").mkdir()
    (tmp_path / "prompts" / "system.md").write_text(
        "You are helpful.\n", encoding="utf-8"
    )
    (tmp_path / "dari.yml").write_text(
        "\n".join(
            [
                "name: claude-sdk-runtime",
                "harness:",
                "  kind: customRuntimeServer",
                "  protocol: dari-runtime-v1",
                "  customRuntimeServer:",
                "    command: sh -c 'uvicorn custom_runtime_server:app --host 0.0.0.0 --port \"${PORT:-8787}\"'",
                "    port: 8787",
                "    health_path: /health",
                "    advance_path: /runtime/advance",
                "instructions:",
                "  system: prompts/system.md",
                "built_in_tools: []",
                "custom_tools: []",
            ]
        ),
        encoding="utf-8",
    )

    loaded = bundle_inspection.load_bundle_details_from_directory(tmp_path)

    assert loaded.manifest.llm is None


def test_root_extension_parser_rejects_duplicate_names() -> None:
    issues: list[str] = []

    parsed = bundle_inspection._parse_root_extensions(
        [
            {"name": "guard", "path": "extensions/guard"},
            {"name": "guard", "path": "extensions/guard"},
        ],
        issues,
    )

    assert [extension.name for extension in parsed] == ["guard"]
    assert any("duplicate declared extension name" in issue for issue in issues)


def test_build_effective_tools_rejects_duplicate_target_path() -> None:
    issues: list[str] = []
    discovered = {
        "tools/repo_search": bundle_inspection.DiscoveredTool(
            source_name="repo_search",
            source_path="tools/repo_search",
            description="Search the repository.",
            input_schema="tools/repo_search/input.schema.json",
            input_schema_json=None,
            output_schema=None,
            output_schema_json=None,
            runtime="typescript",
            handler="tools/repo_search/tool.ts:handler",
        )
    }
    overrides = (
        bundle_inspection.RootToolOverride(
            name="repo_search",
            kind="main",
            path="tools/repo_search",
            runtime="typescript",
            handler="tools/repo_search/tool.ts:handler",
            description="Search.",
        ),
        bundle_inspection.RootToolOverride(
            name="repo_search_alias",
            kind="main",
            path="tools/repo_search",
            runtime="typescript",
            handler="tools/repo_search/tool.ts:handler",
            description="Search again.",
        ),
    )

    bundle_inspection._build_effective_tools(
        root_built_in_tools=(),
        root_tools=overrides,
        discovered_tools=discovered,
        issues=issues,
    )

    assert any("same tool path" in issue for issue in issues)
