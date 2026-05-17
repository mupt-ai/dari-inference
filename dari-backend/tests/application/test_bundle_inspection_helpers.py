from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

import agent_host.application.bundle_inspection as bundle_inspection
from agent_host.application.errors import ManifestValidationError


def _root_tool(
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


def _discovered_tool(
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


def _write_code_first_metadata(root: Path, payload: Any) -> None:
    metadata_dir = root / ".dari"
    metadata_dir.mkdir(exist_ok=True)
    text = payload if isinstance(payload, str) else json.dumps(payload)
    (metadata_dir / "code-first-tools.json").write_text(text, encoding="utf-8")


def _write_legacy_tool(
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


def test_bundle_loading_and_yaml_error_paths(tmp_path: Path) -> None:
    with pytest.raises(ManifestValidationError, match="missing repo-root dari.yml"):
        bundle_inspection.load_bundle_details_from_directory(tmp_path)

    entrypoint_root = tmp_path / "entrypoint"
    entrypoint_root.mkdir()
    (entrypoint_root / "dari.yml").write_text(
        "entrypoint: agent.py:agent\n",
        encoding="utf-8",
    )
    with pytest.raises(ManifestValidationError, match="entrypoint"):
        bundle_inspection.load_bundle_details_from_directory(entrypoint_root)

    assert bundle_inspection._load_yaml_mapping("", tmp_path / "dari.yml") == {}

    with pytest.raises(ManifestValidationError, match="invalid YAML"):
        bundle_inspection._load_yaml_mapping("name: [", tmp_path / "dari.yml")

    with pytest.raises(ManifestValidationError, match="top-level mapping"):
        bundle_inspection._load_yaml_mapping("- name\n", tmp_path / "dari.yml")


def test_bundle_manifest_parser_error_branches(tmp_path: Path) -> None:
    issues: list[str] = []

    assert bundle_inspection._require_harness({}, issues) == ""
    assert bundle_inspection._require_harness({"harness": "other"}, issues) == ""
    assert bundle_inspection._parse_instructions(None, tmp_path, issues) is None
    assert bundle_inspection._parse_instructions("prompt.md", tmp_path, issues) is None
    assert bundle_inspection._parse_instructions({"system": " "}, tmp_path, issues) is None
    assert (
        bundle_inspection._parse_instructions(
            {"system": "missing.md", "extra": True},
            tmp_path,
            issues,
        )
        is None
    )
    assert bundle_inspection._parse_llm(None, issues) is None
    assert bundle_inspection._parse_llm({"default": 1}, issues) is None
    assert (
        bundle_inspection._parse_retry_policy(
            {"maximum_attempts": 0},
            label="retry",
            issues=issues,
        )
        is None
    )

    assert (
        bundle_inspection._load_instruction_text(None, repo_root=tmp_path, issues=issues)
        is None
    )
    assert (
        bundle_inspection._load_instruction_text(
            bundle_inspection.BundleInstructions(system="missing.md"),
            repo_root=tmp_path,
            issues=issues,
        )
        is None
    )
    (tmp_path / "prompt.md").write_bytes(b"\xff")
    assert (
        bundle_inspection._load_instruction_text(
            bundle_inspection.BundleInstructions(system="prompt.md"),
            repo_root=tmp_path,
            issues=issues,
        )
        is None
    )
    assert bundle_inspection._load_agents_md(repo_root=tmp_path, issues=issues) is None
    (tmp_path / "AGENTS.md").write_bytes(b"\xff")
    assert bundle_inspection._load_agents_md(repo_root=tmp_path, issues=issues) is None

    assert any("harness: field is required" in issue for issue in issues)
    assert any("instructions.system: file does not exist" in issue for issue in issues)


def test_sandbox_parser_error_branches(tmp_path: Path) -> None:
    issues: list[str] = []

    assert bundle_inspection._parse_sandbox("sandbox", tmp_path, issues) is None
    assert bundle_inspection._parse_sandbox({"provider": "unknown"}, tmp_path, issues) is None
    assert bundle_inspection._parse_sandbox({"provider": "modal"}, tmp_path, issues) is None
    assert (
        bundle_inspection._parse_sandbox(
            {
                "storage_mount_path": "/data",
                "storage_binding": "bad binding",
                "internet_access": "yes",
            },
            tmp_path,
            issues,
        )
        is not None
    )

    assert bundle_inspection._parse_sandbox_dockerfile("", tmp_path, issues) is None
    assert bundle_inspection._parse_sandbox_resources("resources", issues) is None
    assert bundle_inspection._parse_sandbox_resources({"extra": 1}, issues) is None
    assert bundle_inspection._parse_sandbox_runtimes("runtimes", issues) is None
    assert bundle_inspection._parse_sandbox_runtimes({}, issues) is None
    assert bundle_inspection._parse_sandbox_packages("packages", issues) is None
    assert bundle_inspection._parse_sandbox_packages({"apt": "ripgrep"}, issues) is None
    assert bundle_inspection._parse_sandbox_setup("setup", tmp_path, issues) is None
    assert (
        bundle_inspection._parse_sandbox_setup(
            {"script": "scripts/setup.sh"}, tmp_path, issues
        )
        is None
    )
    assert bundle_inspection._parse_sandbox_setup({"script": " "}, tmp_path, issues) is None
    assert bundle_inspection._parse_string_list(None, "items", issues) == []
    assert bundle_inspection._parse_string_list("not-a-list", "items", issues) == []
    assert bundle_inspection._parse_sandbox_env("env", issues) == {}
    assert (
        bundle_inspection._parse_sandbox_env(
            {1: "value", "BAD-NAME": "value", "OK": 3},
            issues,
        )
        == {}
    )
    assert bundle_inspection._parse_sandbox_secrets("secrets", issues) == []
    assert bundle_inspection._parse_sandbox_secrets(["TOKEN", "TOKEN", "bad-name"], issues) == [
        "TOKEN"
    ]

    assert any("sandbox.provider: expected one of" in issue for issue in issues)
    assert any("sandbox.secrets[1]: duplicate secret name" in issue for issue in issues)


def test_root_list_parsers_cover_invalid_entries() -> None:
    issues: list[str] = []

    assert (
        bundle_inspection._parse_root_built_in_tools(
            "read",
            declared=True,
            issues=issues,
        )
        == ()
    )
    built_ins = bundle_inspection._parse_root_built_in_tools(
        ["read", "not-supported", "read", ""],
        declared=True,
        issues=issues,
    )
    assert [tool.name for tool in built_ins] == ["read"]

    assert bundle_inspection._parse_root_tools("tools", issues) == ()
    parsed_tools = bundle_inspection._parse_root_tools(
        [
            "tool",
            {
                "name": "bad",
                "path": "lib/bad",
                "kind": "sidecar",
                "runtime": "ruby",
                "retries": 1,
                "retry_policy": {},
                "timeout_seconds": 2,
            },
            {
                "name": "external_search",
                "path": "tools/external_search",
                "kind": "external",
                "runtime": "python",
                "handler": "handler.py:main",
                "retries": 1,
                "retry_policy": {},
            },
            {
                "name": "repo_search",
                "path": "tools/repo_search",
            },
            {
                "name": "repo_search_copy",
                "path": "tools/repo_search",
            },
        ],
        issues,
    )
    assert len(parsed_tools) == 4

    assert (
        bundle_inspection._parse_inline_json_schema(
            "schema",
            field_name="schema",
            issues=issues,
        )
        is None
    )
    assert (
        bundle_inspection._parse_inline_json_schema(
            {"type": "not-a-json-schema-type"},
            field_name="schema",
            issues=issues,
        )
        is None
    )

    assert bundle_inspection._parse_root_skills("skills", issues) == ()
    assert (
        bundle_inspection._parse_root_skills(
            [
                "skill",
                {"name": "review", "path": "lib/review"},
                {"name": "", "path": "skills/review"},
            ],
            issues,
        )
        == ()
    )

    assert bundle_inspection._parse_root_extensions("extensions", issues) == ()
    assert (
        bundle_inspection._parse_root_extensions(
            [
                "extension",
                {"name": "guardrails", "path": "lib/guardrails"},
                {"name": "", "path": "extensions/missing-name"},
                {"name": "guardrails", "path": "extensions/not-guardrails"},
                {"name": "guardrails", "path": "extensions/guardrails"},
                {"name": "other", "path": "extensions/guardrails"},
            ],
            issues,
        )
        == (bundle_inspection.RootExtensionOverride("guardrails", "extensions/guardrails"),)
    )

    assert any("built_in_tools: expected a list" in issue for issue in issues)
    assert any("custom_tools[2].runtime: external tools must not set" in issue for issue in issues)
    assert any("extensions[1].path: expected a path under extensions/" in issue for issue in issues)


def test_code_first_metadata_validation_branches(tmp_path: Path) -> None:
    issues: list[str] = []

    for payload in (
        "{",
        [],
        {"version": 2},
        {"version": 1, "tools": "tools"},
        {"version": 1, "tools": ["tool"]},
        {"version": 1, "tools": [{"path": "lib/tool", "input_schema_json": {}}]},
        {"version": 1, "tools": [{"path": "tools/tool.ts", "input_schema_json": {}}]},
        {"version": 1, "tools": [{"path": " ", "input_schema_json": {}}]},
        {"version": 1, "tools": [{"path": "tools/tool"}]},
        {
            "version": 1,
            "tools": [
                {
                    "path": "tools/tool",
                    "input_schema_json": "schema",
                }
            ],
        },
        {
            "version": 1,
            "tools": [
                {
                    "path": "tools/tool",
                    "input_schema_json": {"type": "not-a-json-schema-type"},
                }
            ],
        },
    ):
        _write_code_first_metadata(tmp_path, payload)
        assert bundle_inspection._parse_code_first_tool_metadata(tmp_path, issues) == {}

    _write_code_first_metadata(
        tmp_path,
        {
            "version": 1,
            "tools": [
                {
                    "path": "tools/tool",
                    "input_schema_json": {"type": "object"},
                    "output_schema_json": {"type": "object"},
                },
                {
                    "path": "tools/tool",
                    "input_schema_json": {"type": "object"},
                },
            ],
        },
    )
    metadata = bundle_inspection._parse_code_first_tool_metadata(tmp_path, issues)

    assert metadata["tools/tool"].output_schema_json == {"type": "object"}
    assert any("duplicate code-first tool path" in issue for issue in issues)


def test_code_first_tool_loading_branches(tmp_path: Path) -> None:
    issues: list[str] = []
    metadata = bundle_inspection.CodeFirstToolMetadata(
        input_schema_json={"type": "object"},
        output_schema_json={"type": "object"},
    )

    assert (
        bundle_inspection._load_code_first_tool(
            repo_root=tmp_path,
            relative_path="tools/repo_search",
            override=_root_tool(),
            metadata=metadata,
            issues=issues,
        )
        is None
    )
    file_path = tmp_path / "tools" / "repo_search"
    file_path.parent.mkdir()
    file_path.write_text("", encoding="utf-8")
    assert (
        bundle_inspection._load_code_first_tool(
            repo_root=tmp_path,
            relative_path="tools/repo_search",
            override=_root_tool(),
            metadata=metadata,
            issues=issues,
        )
        is None
    )
    file_path.unlink()
    file_path.mkdir()
    assert (
        bundle_inspection._load_code_first_tool(
            repo_root=tmp_path,
            relative_path="tools/repo_search",
            override=_root_tool(description=None),
            metadata=metadata,
            issues=issues,
        )
        is None
    )
    assert (
        bundle_inspection._load_code_first_tool(
            repo_root=tmp_path,
            relative_path="tools/repo_search",
            override=_root_tool(runtime="python"),
            metadata=metadata,
            issues=issues,
        )
        is None
    )
    assert (
        bundle_inspection._load_code_first_tool(
            repo_root=tmp_path,
            relative_path="tools/repo_search",
            override=_root_tool(handler=None),
            metadata=metadata,
            issues=issues,
        )
        is None
    )

    loaded = bundle_inspection._load_code_first_tool(
        repo_root=tmp_path,
        relative_path="tools/repo_search",
        override=_root_tool(kind="external", runtime=None, handler=None),
        metadata=metadata,
        issues=issues,
    )

    assert loaded is not None
    assert loaded.handler is None
    assert loaded.output_schema_json == {"type": "object"}


def test_tool_discovery_and_legacy_tool_loading_branches(tmp_path: Path) -> None:
    issues: list[str] = []

    assert (
        bundle_inspection._discover_tools(
            tmp_path,
            issues,
            referenced_tools={"tools/repo_search": _root_tool()},
        )
        == {}
    )
    tools_root = tmp_path / "tools"
    tools_root.mkdir()
    assert (
        bundle_inspection._discover_tools(
            tmp_path,
            issues,
            referenced_tools={"tools/repo_search": _root_tool()},
        )
        == {}
    )
    file_tool = tools_root / "file_tool"
    file_tool.write_text("", encoding="utf-8")
    assert (
        bundle_inspection._discover_tools(
            tmp_path,
            issues,
            referenced_tools={"tools/file_tool": _root_tool(path="tools/file_tool")},
        )
        == {}
    )

    tool_dir = tools_root / "repo_search"
    tool_dir.mkdir()
    assert (
        bundle_inspection._load_tool_dir(
            tool_dir=tool_dir,
            repo_root=tmp_path,
            override=_root_tool(),
            issues=issues,
        )
        is None
    )

    tool_dir = _write_legacy_tool(
        tmp_path,
        content=(
            "name: repo_search\n"
            "description: Search files.\n"
            "runtime: ruby\n"
            "handler: missing.ts:handler\n"
            "input_schema: input.schema.json\n"
            "output_schema: output.schema.json\n"
            "timeout_seconds: 5\n"
        ),
        input_schema='{"type":"not-a-json-schema-type"}\n',
        output_schema="{\n",
    )
    assert (
        bundle_inspection._load_tool_dir(
            tool_dir=tool_dir,
            repo_root=tmp_path,
            override=_root_tool(
                runtime="python",
                handler="handler.ts:handler",
                timeout_seconds=10,
            ),
            issues=issues,
        )
        is not None
    )

    tool_dir = _write_legacy_tool(
        tmp_path,
        content=(
            "name: repo_search\n"
            "runtime: typescript\n"
            "handler: handler.ts:handler\n"
            "input_schema: input.schema.json\n"
        ),
    )
    assert (
        bundle_inspection._load_tool_dir(
            tool_dir=tool_dir,
            repo_root=tmp_path,
            override=_root_tool(),
            issues=issues,
        )
        is None
    )

    tool_dir = _write_legacy_tool(
        tmp_path,
        content=(
            "name: repo_search\n"
            "description: Search files.\n"
            "input_schema: input.schema.json\n"
        ),
    )
    assert (
        bundle_inspection._load_tool_dir(
            tool_dir=tool_dir,
            repo_root=tmp_path,
            override=_root_tool(runtime=None, handler=None),
            issues=issues,
        )
        is None
    )

    tool_dir = _write_legacy_tool(
        tmp_path,
        content=(
            "name: repo_search\n"
            "description: Search files.\n"
            "runtime: python\n"
            "handler: handler.ts:handler\n"
            "input_schema: input.schema.json\n"
            "retries: 2\n"
            "retry_policy: {}\n"
            "timeout_seconds: 5\n"
        ),
    )
    assert (
        bundle_inspection._load_tool_dir(
            tool_dir=tool_dir,
            repo_root=tmp_path,
            override=_root_tool(handler=None, retries=3),
            issues=issues,
        )
        is not None
    )

    tool_dir = _write_legacy_tool(
        tmp_path,
        content=(
            "name: external_search\n"
            "description: Search files.\n"
            "runtime: python\n"
            "handler: handler.ts:handler\n"
            "input_schema: input.schema.json\n"
            "retries: 1\n"
            "retry_policy: {}\n"
        ),
    )
    loaded = bundle_inspection._load_tool_dir(
        tool_dir=tool_dir,
        repo_root=tmp_path,
        override=_root_tool(
            name="external_search",
            kind="external",
            runtime=None,
            handler=None,
        ),
        issues=issues,
    )

    assert loaded is not None
    assert loaded.execution_mode if hasattr(loaded, "execution_mode") else True
    assert any("runtime: does not match root tool runtime" in issue for issue in issues)
    assert any("external tools must not set runtime" in issue for issue in issues)


def test_effective_tool_and_reference_helpers_cover_edge_cases(tmp_path: Path) -> None:
    issues: list[str] = []
    retry_policy = bundle_inspection.ManifestRetryPolicy(maximum_attempts=2)

    assert bundle_inspection._parse_tool_retry_config(
        {"retries": 1, "retry_policy": {}},
        execution_kind="external",
        relative_dir="tools/repo_search",
        override_retries=None,
        override_retry_policy=None,
        issues=issues,
    ) == (None, None)
    assert bundle_inspection._parse_tool_retry_config(
        {"retries": 1, "retry_policy": {"maximum_attempts": 2}},
        execution_kind="main",
        relative_dir="tools/repo_search",
        override_retries=3,
        override_retry_policy=None,
        issues=issues,
    ) == (3, None)
    assert bundle_inspection._parse_tool_retry_config(
        {"retries": 1, "retry_policy": {"maximum_attempts": 3}},
        execution_kind="main",
        relative_dir="tools/repo_search",
        override_retries=None,
        override_retry_policy=retry_policy,
        issues=issues,
    ) == (None, retry_policy)

    built_ins = [bundle_inspection.BuiltInTool(name="read", execution_mode="main")]
    root_tools = (
        _root_tool(name="read", path="tools/read"),
        _root_tool(name="missing", path="tools/missing"),
        _root_tool(name="repo_search", path="tools/repo_search"),
        _root_tool(name="repo_search", path="tools/other"),
    )
    discovered = {
        "tools/repo_search": _discovered_tool("tools/repo_search"),
        "tools/other": _discovered_tool("tools/other", source_name="other"),
    }
    built_in_tools, custom_tools = bundle_inspection._build_effective_tools(
        root_built_in_tools=tuple(built_ins),
        root_tools=root_tools,
        discovered_tools=discovered,
        issues=issues,
    )
    assert [tool.name for tool in built_in_tools] == ["read"]
    assert [tool.name for tool in custom_tools] == ["repo_search", "repo_search"]

    assert bundle_inspection._normalize_relative_path(" tools/a ", label="path", issues=issues) == "tools/a"
    assert bundle_inspection._normalize_relative_path("", label="path", issues=issues) is None
    assert bundle_inspection._normalize_relative_path("/tmp/a", label="path", issues=issues) is None
    assert bundle_inspection._normalize_relative_path("tools/../a", label="path", issues=issues) is None

    assert (
        bundle_inspection._validate_repo_file_reference(
            "file", "missing.txt", tmp_path, issues
        )
        is None
    )
    assert (
        bundle_inspection._validate_repo_file_reference(
            "file", " ", tmp_path, issues
        )
        is None
    )
    tool_dir = tmp_path / "tools" / "repo_search"
    tool_dir.mkdir(parents=True)
    assert (
        bundle_inspection._validate_tool_file_reference(
            field_name="schema",
            raw_value="missing.schema.json",
            tool_dir=tool_dir,
            repo_root=tmp_path,
            issues=issues,
        )
        is None
    )
    assert (
        bundle_inspection._validate_tool_file_reference(
            field_name="schema",
            raw_value=" ",
            tool_dir=tool_dir,
            repo_root=tmp_path,
            issues=issues,
        )
        is None
    )
    assert (
        bundle_inspection._validate_repo_handler_reference(
            field_name="handler",
            raw_value=None,
            repo_root=tmp_path,
            source_path="tools/repo_search",
            issues=issues,
        )
        is None
    )
    assert (
        bundle_inspection._validate_repo_handler_reference(
            field_name="handler",
            raw_value="handler.ts",
            repo_root=tmp_path,
            source_path="tools/repo_search",
            issues=issues,
        )
        is None
    )
    assert (
        bundle_inspection._validate_repo_handler_reference(
            field_name="handler",
            raw_value="/abs.ts:handler",
            repo_root=tmp_path,
            source_path="tools/repo_search",
            issues=issues,
        )
        is None
    )
    assert (
        bundle_inspection._validate_repo_handler_reference(
            field_name="handler",
            raw_value="tools/other.ts:handler",
            repo_root=tmp_path,
            source_path="tools/repo_search",
            issues=issues,
        )
        is None
    )
    assert (
        bundle_inspection._validate_repo_handler_reference(
            field_name="handler",
            raw_value="tools/repo_search:handler",
            repo_root=tmp_path,
            source_path="tools/repo_search",
            issues=issues,
        )
        is None
    )
    assert (
        bundle_inspection._validate_repo_handler_reference(
            field_name="handler",
            raw_value="tools/repo_search/missing.ts:handler",
            repo_root=tmp_path,
            source_path="tools/repo_search",
            issues=issues,
        )
        is None
    )
    assert (
        bundle_inspection._validate_handler_reference(
            field_name="handler",
            raw_value="handler.ts",
            tool_dir=tool_dir,
            repo_root=tmp_path,
            issues=issues,
        )
        is None
    )
    assert (
        bundle_inspection._validate_handler_reference(
            field_name="handler",
            raw_value="/abs.ts:handler",
            tool_dir=tool_dir,
            repo_root=tmp_path,
            issues=issues,
        )
        is None
    )
    assert (
        bundle_inspection._validate_handler_reference(
            field_name="handler",
            raw_value="missing.ts:handler",
            tool_dir=tool_dir,
            repo_root=tmp_path,
            issues=issues,
        )
        is None
    )

    schema_path = tmp_path / "bad.schema.json"
    schema_path.write_text("{\n", encoding="utf-8")
    bundle_inspection._validate_json_schema_file(
        field_name="schema",
        repo_root=tmp_path,
        relative_path="bad.schema.json",
        issues=issues,
    )
    schema_path.write_text('{"type":"not-a-json-schema-type"}\n', encoding="utf-8")
    bundle_inspection._validate_json_schema_file(
        field_name="schema",
        repo_root=tmp_path,
        relative_path="bad.schema.json",
        issues=issues,
    )

    assert any("duplicate tool name" in issue for issue in issues)
    assert any("must point inside" in issue for issue in issues)


def test_extension_and_skill_helper_error_branches(tmp_path: Path) -> None:
    issues: list[str] = []

    (tmp_path / "extensions").write_text("", encoding="utf-8")
    assert (
        bundle_inspection._build_effective_extensions(
            root_extensions=(),
            repo_root=tmp_path,
            extensions_declared=True,
            issues=issues,
        )
        == []
    )
    (tmp_path / "extensions").unlink()
    extensions_root = tmp_path / "extensions"
    extensions_root.mkdir()
    (extensions_root / ".hidden").mkdir()
    (extensions_root / "guardrails").write_text("", encoding="utf-8")
    assert (
        bundle_inspection._build_effective_extensions(
            root_extensions=(),
            repo_root=tmp_path,
            extensions_declared=True,
            issues=issues,
        )
        == []
    )

    extension_dir = extensions_root / "package-entry"
    extension_dir.mkdir()
    assert not bundle_inspection._has_pi_discoverable_extension_entry(extension_dir)
    (extension_dir / "package.json").write_text("{\n", encoding="utf-8")
    assert not bundle_inspection._has_pi_discoverable_extension_entry(extension_dir)
    (extension_dir / "package.json").write_text('{"pi":{"extensions":["guard"]}}\n', encoding="utf-8")
    assert bundle_inspection._has_pi_discoverable_extension_entry(extension_dir)

    missing_extension = extensions_root / "missing"
    assert (
        bundle_inspection._load_extension_dir(
            extension_dir=missing_extension,
            declared_name="missing",
            repo_root=tmp_path,
            issues=issues,
            label="extensions[0]",
        )
        is None
    )
    assert (
        bundle_inspection._load_extension_dir(
            extension_dir=extensions_root / "guardrails",
            declared_name="guardrails",
            repo_root=tmp_path,
            issues=issues,
            label="extensions[0]",
        )
        is None
    )
    loaded_extension = bundle_inspection._load_extension_dir(
        extension_dir=extension_dir,
        declared_name="other",
        repo_root=tmp_path,
        issues=issues,
        label="extensions[0]",
    )
    assert loaded_extension is not None

    skills_root = tmp_path / "skills"
    skills_root.mkdir()
    missing_skill = skills_root / "missing"
    assert (
        bundle_inspection._load_skill_dir(
            skill_dir=missing_skill,
            declared_name="missing",
            repo_root=tmp_path,
            issues=issues,
            label="skills[0]",
        )
        is None
    )
    skill_file_path = skills_root / "file-skill"
    skill_file_path.write_text("", encoding="utf-8")
    assert (
        bundle_inspection._load_skill_dir(
            skill_dir=skill_file_path,
            declared_name="file-skill",
            repo_root=tmp_path,
            issues=issues,
            label="skills[0]",
        )
        is None
    )
    skill_dir = skills_root / "review"
    skill_dir.mkdir()
    assert (
        bundle_inspection._load_skill_dir(
            skill_dir=skill_dir,
            declared_name="review",
            repo_root=tmp_path,
            issues=issues,
            label="skills[0]",
        )
        is None
    )
    skill_file = skill_dir / "SKILL.md"
    skill_file.write_bytes(b"\xff")
    assert (
        bundle_inspection._load_skill_dir(
            skill_dir=skill_dir,
            declared_name="review",
            repo_root=tmp_path,
            issues=issues,
            label="skills[0]",
        )
        is None
    )
    skill_file.write_text("---\nname: review\n", encoding="utf-8")
    assert (
        bundle_inspection._load_skill_dir(
            skill_dir=skill_dir,
            declared_name="review",
            repo_root=tmp_path,
            issues=issues,
            label="skills[0]",
        )
        is None
    )
    assert (
        bundle_inspection._parse_markdown_frontmatter(
            "---\n- name\n---\nbody",
            relative_dir="skills/review",
            issues=issues,
        )
        is None
    )
    assert (
        bundle_inspection._parse_markdown_frontmatter(
            "---\nname: [\n---\nbody",
            relative_dir="skills/review",
            issues=issues,
        )
        is None
    )
    assert (
        bundle_inspection._parse_markdown_frontmatter(
            "---\n\n---\nbody",
            relative_dir="skills/review",
            issues=issues,
        )
        == {}
    )
    assert bundle_inspection._parse_skill_name(None, "review", issues, "skills/review") == "review"
    assert bundle_inspection._parse_skill_name("other", "review", issues, "skills/review") == "other"
    assert (
        bundle_inspection._parse_skill_name(
            "x" * 65,
            "review",
            issues,
            "skills/review",
        )
        == "x" * 65
    )

    assert any("extensions: expected extensions/ to be a directory" in issue for issue in issues)
    assert any("SKILL.md: file must be valid UTF-8 text" in issue for issue in issues)
