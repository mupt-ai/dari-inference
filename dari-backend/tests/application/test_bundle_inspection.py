from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from agent_host.application.bundle_inspection import load_bundle_from_directory
from agent_host.application.errors import ManifestValidationError
from agent_host.domain import ExecutionBackendProvider
from agent_host.execution.runtime.managed import DEFAULT_MANAGED_BUILTIN_TOOLS


def _default_manifest() -> dict[str, Any]:
    return {
        "name": "support-agent",
        "harness": "pi",
        "instructions": {"system": "prompts/system.md"},
        "llm": {"model": "openai/gpt-5.5"},
        "sandbox": {
            "provider": "e2b",
            "provider_api_key_secret": "E2B_API_KEY",
            "dockerfile": "Dockerfile",
        },
        "skills": [{"name": "review", "path": "skills/review"}],
    }


def _default_skill_frontmatter() -> dict[str, Any]:
    return {"name": "review", "description": "Review code changes."}


def _render_skill(
    frontmatter: dict[str, Any] | None,
    body: str = "Review the current code changes.\n",
) -> str:
    if frontmatter is None:
        return body
    return "---\n" + yaml.safe_dump(frontmatter, sort_keys=False) + "---\n\n" + body


def _write_bundle(
    root: Path,
    *,
    manifest: dict[str, Any] | None = None,
    skill_frontmatter: dict[str, Any] | None = None,
    skill_body: str = "Review the current code changes.\n",
    skill_text: str | None = None,
    skill_path: str = "skills/review",
    include_dockerfile: bool = True,
) -> None:
    """Write a minimal repo-layout bundle under `root`.

    `manifest` is a structured dict; it is emitted as YAML. If omitted, the
    default manifest is used. Callers that need a malformed manifest can
    override fields explicitly (including passing unknown keys).

    `skill_frontmatter` is a structured dict of SKILL.md frontmatter keys;
    pass `skill_text` instead for cases that intentionally malform the skill
    file (no frontmatter, etc.).
    """
    manifest_payload = _default_manifest() if manifest is None else manifest
    frontmatter = (
        _default_skill_frontmatter()
        if skill_frontmatter is None and skill_text is None
        else skill_frontmatter
    )

    (root / "prompts").mkdir(parents=True, exist_ok=True)
    (root / skill_path).mkdir(parents=True, exist_ok=True)
    if include_dockerfile:
        (root / "Dockerfile").write_text("FROM node:20-bookworm\n", encoding="utf-8")
    (root / "prompts" / "system.md").write_text("System prompt.\n", encoding="utf-8")
    skill_file_text = (
        skill_text if skill_text is not None else _render_skill(frontmatter, skill_body)
    )
    (root / skill_path / "SKILL.md").write_text(skill_file_text, encoding="utf-8")
    (root / "dari.yml").write_text(
        yaml.safe_dump(manifest_payload, sort_keys=False), encoding="utf-8"
    )


def _write_tool(root: Path, *, name: str) -> None:
    tool_dir = root / "tools" / "repo_search"
    tool_dir.mkdir(parents=True, exist_ok=True)
    (tool_dir / "tool.yml").write_text(
        yaml.safe_dump(
            {
                "name": name,
                "description": "Search the repository.",
                "runtime": "typescript",
                "handler": "handler.ts:main",
                "input_schema": "input.schema.json",
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    (tool_dir / "input.schema.json").write_text('{"type":"object"}\n', encoding="utf-8")
    (tool_dir / "handler.ts").write_text(
        "export function main(input: unknown) { return input; }\n",
        encoding="utf-8",
    )


def test_load_bundle_from_directory_defaults_built_in_tools_when_omitted(
    tmp_path: Path,
) -> None:
    _write_bundle(tmp_path)

    loaded = load_bundle_from_directory(tmp_path)

    assert (
        tuple(tool.name for tool in loaded.built_in_tools)
        == DEFAULT_MANAGED_BUILTIN_TOOLS
    )


def test_load_bundle_from_directory_accepts_router_backend_without_llm(
    tmp_path: Path,
) -> None:
    manifest = _default_manifest()
    manifest.pop("llm")
    manifest["model_backend"] = {"router_id": " rtr_123 "}
    _write_bundle(tmp_path, manifest=manifest)

    loaded = load_bundle_from_directory(tmp_path)

    assert loaded.llm is None
    assert loaded.model_backend is not None
    assert loaded.model_backend.kind == "router"
    assert loaded.model_backend.router_id == "rtr_123"


def test_load_bundle_from_directory_accepts_explicit_empty_built_in_tools(
    tmp_path: Path,
) -> None:
    manifest = _default_manifest()
    manifest["built_in_tools"] = []
    _write_bundle(tmp_path, manifest=manifest)

    loaded = load_bundle_from_directory(tmp_path)

    assert loaded.built_in_tools == ()


def test_load_bundle_from_directory_accepts_selected_built_in_tools(
    tmp_path: Path,
) -> None:
    manifest = _default_manifest()
    manifest["built_in_tools"] = ["read"]
    _write_bundle(tmp_path, manifest=manifest)

    loaded = load_bundle_from_directory(tmp_path)

    assert tuple(tool.name for tool in loaded.built_in_tools) == ("read",)


def test_load_bundle_from_directory_rejects_legacy_tools_key(
    tmp_path: Path,
) -> None:
    manifest = _default_manifest()
    manifest["tools"] = [
        {"name": "repo_search", "path": "tools/repo_search", "kind": "main"}
    ]
    _write_bundle(tmp_path, manifest=manifest)

    with pytest.raises(ManifestValidationError) as excinfo:
        load_bundle_from_directory(tmp_path)

    assert "tools: unsupported field" in str(excinfo.value)


def test_load_bundle_from_directory_rejects_built_ins_in_custom_tools(
    tmp_path: Path,
) -> None:
    manifest = _default_manifest()
    manifest["custom_tools"] = [{"name": "read", "kind": "main"}]
    _write_bundle(tmp_path, manifest=manifest)

    with pytest.raises(ManifestValidationError) as excinfo:
        load_bundle_from_directory(tmp_path)

    assert "custom_tools[0].path" in str(excinfo.value)
    assert "built_in_tools" in str(excinfo.value)


def test_load_bundle_from_directory_rejects_custom_tool_named_like_builtin(
    tmp_path: Path,
) -> None:
    manifest = _default_manifest()
    manifest["built_in_tools"] = []
    manifest["custom_tools"] = [
        {"name": "read", "path": "tools/repo_search", "kind": "main"}
    ]
    _write_bundle(tmp_path, manifest=manifest)
    _write_tool(tmp_path, name="repo_search")

    with pytest.raises(ManifestValidationError) as excinfo:
        load_bundle_from_directory(tmp_path)

    assert "custom_tools[0].name" in str(excinfo.value)
    assert "reserved" in str(excinfo.value)


def test_load_bundle_from_directory_rejects_tool_manifest_named_like_builtin(
    tmp_path: Path,
) -> None:
    manifest = _default_manifest()
    manifest["built_in_tools"] = []
    manifest["custom_tools"] = [
        {"name": "repo_search", "path": "tools/repo_search", "kind": "main"}
    ]
    _write_bundle(tmp_path, manifest=manifest)
    _write_tool(tmp_path, name="read")

    with pytest.raises(ManifestValidationError) as excinfo:
        load_bundle_from_directory(tmp_path)

    assert "tools/repo_search.tool.name" in str(excinfo.value)
    assert "reserved" in str(excinfo.value)


def test_load_bundle_from_directory_accepts_omitted_sandbox_dockerfile(
    tmp_path: Path,
) -> None:
    manifest = _default_manifest()
    manifest["sandbox"].pop("dockerfile")
    _write_bundle(tmp_path, manifest=manifest, include_dockerfile=False)

    loaded = load_bundle_from_directory(tmp_path)

    assert loaded.sandbox is not None
    assert loaded.sandbox.dockerfile is None


def test_load_bundle_from_directory_accepts_modal_sandbox_provider(
    tmp_path: Path,
) -> None:
    manifest = _default_manifest()
    manifest["sandbox"]["provider"] = "modal"
    _write_bundle(tmp_path, manifest=manifest)

    loaded = load_bundle_from_directory(tmp_path)

    assert loaded.sandbox is not None
    assert loaded.sandbox.provider is ExecutionBackendProvider.MODAL


def test_load_bundle_from_directory_accepts_sandbox_resources(
    tmp_path: Path,
) -> None:
    manifest = _default_manifest()
    manifest["sandbox"].update(
        {
            "env": {"APP_ENV": "production"},
            "secrets": ["INTERNAL_API_TOKEN"],
            "resources": {"cpu": 4, "memory_mb": 8192},
        }
    )
    _write_bundle(tmp_path, manifest=manifest)

    loaded = load_bundle_from_directory(tmp_path)

    assert loaded.sandbox is not None
    assert loaded.sandbox.dockerfile == "Dockerfile"
    assert loaded.sandbox.env == {"APP_ENV": "production"}
    assert loaded.sandbox.secrets == ("INTERNAL_API_TOKEN",)
    assert loaded.sandbox.resources is not None
    assert loaded.sandbox.resources.cpu == 4
    assert loaded.sandbox.resources.memory_mb == 8192


def test_load_bundle_from_directory_accepts_sandbox_runtimes_packages_and_setup(
    tmp_path: Path,
) -> None:
    manifest = _default_manifest()
    manifest["sandbox"].pop("dockerfile")
    manifest["sandbox"].update(
        {
            "provider": None,
            "runtimes": {"node": "20", "python": "3.13", "go": "1.23.4"},
            "packages": {"apt": ["ripgrep", "git"]},
            "setup": {"script": "scripts/setup.sh"},
        }
    )
    del manifest["sandbox"]["provider"]
    _write_bundle(tmp_path, manifest=manifest, include_dockerfile=False)
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "setup.sh").write_text(
        "#!/usr/bin/env bash\nset -euo pipefail\n", encoding="utf-8"
    )

    loaded = load_bundle_from_directory(tmp_path)

    assert loaded.sandbox is not None
    assert loaded.sandbox.provider.value == "e2b"
    assert loaded.sandbox.runtimes is not None
    assert loaded.sandbox.runtimes.node == "20"
    assert loaded.sandbox.runtimes.python == "3.13"
    assert loaded.sandbox.runtimes.go == "1.23.4"
    assert loaded.sandbox.packages is not None
    assert loaded.sandbox.packages.apt == ("ripgrep", "git")
    assert loaded.sandbox.setup is not None
    assert loaded.sandbox.setup.script == "scripts/setup.sh"


def test_load_bundle_from_directory_rejects_dockerfile_with_managed_sandbox_fields(
    tmp_path: Path,
) -> None:
    manifest = _default_manifest()
    manifest["sandbox"]["runtimes"] = {"node": "20"}
    _write_bundle(tmp_path, manifest=manifest)

    with pytest.raises(ManifestValidationError, match="cannot be combined"):
        load_bundle_from_directory(tmp_path)


def test_load_bundle_from_directory_accepts_root_tool_runtime_and_handler(
    tmp_path: Path,
) -> None:
    manifest = _default_manifest()
    manifest["sandbox"].pop("dockerfile")
    manifest["custom_tools"] = [
        {
            "name": "repo_search",
            "path": "tools/repo_search",
            "kind": "main",
            "runtime": "typescript",
            "handler": "handler.ts:main",
            "retries": 2,
            "timeout_seconds": 20,
        }
    ]
    _write_bundle(tmp_path, manifest=manifest, include_dockerfile=False)
    tool_dir = tmp_path / "tools" / "repo_search"
    tool_dir.mkdir(parents=True)
    (tool_dir / "tool.yml").write_text(
        "name: repo_search\n"
        "description: Search files.\n"
        "input_schema: input.schema.json\n",
        encoding="utf-8",
    )
    (tool_dir / "input.schema.json").write_text('{"type":"object"}\n', encoding="utf-8")
    (tool_dir / "handler.ts").write_text(
        "export function main() { return {}; }\n", encoding="utf-8"
    )

    loaded = load_bundle_from_directory(tmp_path)

    assert len(loaded.custom_tools) == 1
    tool = loaded.custom_tools[0]
    assert tool.runtime == "typescript"
    assert tool.handler == "tools/repo_search/handler.ts:main"
    assert tool.retries == 2
    assert tool.timeout_seconds == 20


def test_load_bundle_from_directory_rejects_inline_schema_in_custom_tools(
    tmp_path: Path,
) -> None:
    manifest = _default_manifest()
    manifest["sandbox"].pop("dockerfile")
    manifest["custom_tools"] = [
        {
            "name": "repo_search",
            "path": "tools/repo_search",
            "kind": "main",
            "input_schema_json": {"type": "object"},
        }
    ]
    _write_bundle(tmp_path, manifest=manifest, include_dockerfile=False)

    with pytest.raises(
        ManifestValidationError, match="input_schema_json.*unsupported field"
    ):
        load_bundle_from_directory(tmp_path)


def test_load_bundle_from_directory_rejects_file_tool_path_without_metadata(
    tmp_path: Path,
) -> None:
    manifest = _default_manifest()
    manifest["sandbox"].pop("dockerfile")
    manifest["custom_tools"] = [
        {
            "name": "repo_search",
            "path": "tools/repo_search.ts",
            "kind": "main",
        }
    ]
    _write_bundle(tmp_path, manifest=manifest, include_dockerfile=False)
    (tmp_path / "tools").mkdir(parents=True)
    (tmp_path / "tools" / "repo_search.ts").write_text("", encoding="utf-8")

    with pytest.raises(
        ManifestValidationError, match="referenced tool path must be a directory"
    ):
        load_bundle_from_directory(tmp_path)


def test_load_bundle_from_directory_rejects_file_code_first_tool_metadata(
    tmp_path: Path,
) -> None:
    manifest = _default_manifest()
    manifest["sandbox"].pop("dockerfile")
    manifest["custom_tools"] = [
        {
            "name": "repo_search",
            "path": "tools/repo_search.ts",
            "kind": "main",
            "runtime": "typescript",
            "handler": "tools/repo_search.ts:handler",
            "description": "Search files.",
        }
    ]
    _write_bundle(tmp_path, manifest=manifest, include_dockerfile=False)
    (tmp_path / "tools").mkdir(parents=True)
    (tmp_path / "tools" / "repo_search.ts").write_text("", encoding="utf-8")
    (tmp_path / ".dari").mkdir()
    (tmp_path / ".dari" / "code-first-tools.json").write_text(
        '{"version":1,"tools":[{"path":"tools/repo_search.ts",'
        '"input_schema_json":{"type":"object"}}]}',
        encoding="utf-8",
    )

    with pytest.raises(ManifestValidationError, match="expected a tool directory"):
        load_bundle_from_directory(tmp_path)


def test_load_bundle_from_directory_accepts_folder_code_first_tool_metadata(
    tmp_path: Path,
) -> None:
    manifest = _default_manifest()
    manifest["sandbox"].pop("dockerfile")
    manifest["custom_tools"] = [
        {
            "name": "repo_search",
            "path": "tools/repo_search",
            "kind": "main",
            "runtime": "typescript",
            "handler": "tools/repo_search/tool.ts:handler",
            "description": "Search files.",
        }
    ]
    _write_bundle(tmp_path, manifest=manifest, include_dockerfile=False)
    tool_dir = tmp_path / "tools" / "repo_search"
    tool_dir.mkdir(parents=True)
    (tool_dir / "tool.ts").write_text(
        "export const inputSchema = { type: 'object' };\n"
        "export function handler(input: unknown) { return input; }\n",
        encoding="utf-8",
    )
    (tmp_path / ".dari").mkdir()
    (tmp_path / ".dari" / "code-first-tools.json").write_text(
        '{"version":1,"tools":[{"path":"tools/repo_search",'
        '"input_schema_json":{"type":"object"}}]}',
        encoding="utf-8",
    )

    loaded = load_bundle_from_directory(tmp_path)

    assert len(loaded.custom_tools) == 1
    tool = loaded.custom_tools[0]
    assert tool.source_path == "tools/repo_search"
    assert tool.input_schema_json == {"type": "object"}
    assert tool.handler == "tools/repo_search/tool.ts:handler"


def test_load_bundle_from_directory_rejects_code_first_handler_outside_source_path(
    tmp_path: Path,
) -> None:
    manifest = _default_manifest()
    manifest["sandbox"].pop("dockerfile")
    manifest["custom_tools"] = [
        {
            "name": "repo_search",
            "path": "tools/repo_search",
            "kind": "main",
            "runtime": "typescript",
            "handler": "tools/other.ts:handler",
            "description": "Search files.",
        }
    ]
    _write_bundle(tmp_path, manifest=manifest, include_dockerfile=False)
    (tmp_path / ".dari").mkdir()
    (tmp_path / ".dari" / "code-first-tools.json").write_text(
        '{"version":1,"tools":[{"path":"tools/repo_search",'
        '"input_schema_json":{"type":"object"}}]}',
        encoding="utf-8",
    )
    (tmp_path / "tools" / "repo_search").mkdir(parents=True)
    (tmp_path / "tools" / "repo_search" / "tool.ts").write_text("", encoding="utf-8")
    (tmp_path / "tools" / "other.ts").write_text(
        "export function handler(input: unknown) { return input; }\n",
        encoding="utf-8",
    )

    with pytest.raises(ManifestValidationError, match="must point inside"):
        load_bundle_from_directory(tmp_path)


def test_load_bundle_from_directory_accepts_non_default_dockerfile_path(
    tmp_path: Path,
) -> None:
    manifest = _default_manifest()
    manifest["sandbox"]["dockerfile"] = "docker/Dockerfile.prod"
    _write_bundle(tmp_path, manifest=manifest, include_dockerfile=False)
    (tmp_path / "docker").mkdir()
    (tmp_path / "docker" / "Dockerfile.prod").write_text(
        "FROM node:20-bookworm\n", encoding="utf-8"
    )

    loaded = load_bundle_from_directory(tmp_path)

    assert loaded.sandbox is not None
    assert loaded.sandbox.dockerfile == "docker/Dockerfile.prod"


def test_load_bundle_from_directory_rejects_dockerfile_path_outside_bundle(
    tmp_path: Path,
) -> None:
    manifest = _default_manifest()
    manifest["sandbox"]["dockerfile"] = "../outside/Dockerfile"
    _write_bundle(tmp_path, manifest=manifest, include_dockerfile=False)

    with pytest.raises(ManifestValidationError, match="sandbox.dockerfile"):
        load_bundle_from_directory(tmp_path)


def test_load_bundle_from_directory_rejects_missing_dockerfile_file(
    tmp_path: Path,
) -> None:
    manifest = _default_manifest()
    manifest["sandbox"]["dockerfile"] = "missing/Dockerfile"
    _write_bundle(tmp_path, manifest=manifest, include_dockerfile=False)

    with pytest.raises(ManifestValidationError, match="does not exist in the bundle"):
        load_bundle_from_directory(tmp_path)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("runtime", {"dockerfile": "Dockerfile"}),
        ("env", {"APP_ENV": "production"}),
        ("secrets", ["INTERNAL_API_TOKEN"]),
    ],
)
def test_load_bundle_from_directory_rejects_removed_top_level_fields(
    tmp_path: Path, field: str, value: Any
) -> None:
    manifest = _default_manifest()
    manifest[field] = value
    _write_bundle(tmp_path, manifest=manifest)

    with pytest.raises(ManifestValidationError, match=f"{field}: unsupported field"):
        load_bundle_from_directory(tmp_path)


def test_load_bundle_from_directory_normalizes_declared_skills(
    tmp_path: Path,
) -> None:
    _write_bundle(
        tmp_path,
        skill_frontmatter={
            "name": "review",
            "description": "Review code changes.",
            "disable-model-invocation": True,
            "metadata": {"topic": "review"},
        },
    )

    manifest = load_bundle_from_directory(tmp_path)

    assert [skill.to_dict() for skill in manifest.skills] == [
        {
            "name": "review",
            "source_path": "skills/review",
            "skill_file": "skills/review/SKILL.md",
            "description": "Review code changes.",
            "disable_model_invocation": True,
        }
    ]


def test_load_bundle_from_directory_uses_directory_name_when_skill_name_missing(
    tmp_path: Path,
) -> None:
    _write_bundle(
        tmp_path,
        skill_frontmatter={"description": "Review code changes."},
    )

    manifest = load_bundle_from_directory(tmp_path)

    assert [skill.to_dict() for skill in manifest.skills] == [
        {
            "name": "review",
            "source_path": "skills/review",
            "skill_file": "skills/review/SKILL.md",
            "description": "Review code changes.",
        }
    ]


def test_load_bundle_from_directory_ignores_unknown_skill_frontmatter_keys(
    tmp_path: Path,
) -> None:
    _write_bundle(
        tmp_path,
        skill_frontmatter={
            "name": "review",
            "description": "Review code changes.",
            "disable_model_invocation": True,
            "allowed-tools": "read",
        },
    )

    manifest = load_bundle_from_directory(tmp_path)

    assert [skill.to_dict() for skill in manifest.skills] == [
        {
            "name": "review",
            "source_path": "skills/review",
            "skill_file": "skills/review/SKILL.md",
            "description": "Review code changes.",
        }
    ]


@pytest.mark.parametrize(
    ("skills_block", "error_fragment"),
    [
        (
            [
                {"name": "review", "path": "skills/review"},
                {"name": "review", "path": "skills/other-review"},
            ],
            "duplicate declared skill name",
        ),
        (
            [
                {"name": "review", "path": "skills/review"},
                {"name": "review-two", "path": "skills/review"},
            ],
            "duplicate declared skill path",
        ),
    ],
)
def test_load_bundle_from_directory_rejects_duplicate_declared_skills(
    tmp_path: Path,
    skills_block: list[dict[str, str]],
    error_fragment: str,
) -> None:
    manifest = _default_manifest()
    manifest["skills"] = skills_block
    _write_bundle(tmp_path, manifest=manifest)

    with pytest.raises(ManifestValidationError, match=error_fragment):
        load_bundle_from_directory(tmp_path)


def test_load_bundle_from_directory_rejects_skill_name_mismatch(
    tmp_path: Path,
) -> None:
    _write_bundle(
        tmp_path,
        skill_frontmatter={"name": "reviewer", "description": "Review code changes."},
    )

    with pytest.raises(
        ManifestValidationError, match="skill name must match parent directory name"
    ):
        load_bundle_from_directory(tmp_path)


def test_load_bundle_from_directory_rejects_skill_name_that_mismatches_directory(
    tmp_path: Path,
) -> None:
    manifest = _default_manifest()
    manifest["skills"] = [{"name": "reviewer", "path": "skills/review"}]
    _write_bundle(
        tmp_path,
        manifest=manifest,
        skill_frontmatter={"name": "reviewer", "description": "Review code changes."},
    )

    with pytest.raises(
        ManifestValidationError, match="must match parent directory name"
    ):
        load_bundle_from_directory(tmp_path)


def test_load_bundle_from_directory_requires_skill_description(
    tmp_path: Path,
) -> None:
    _write_bundle(tmp_path, skill_text="Review the current code changes.\n")

    with pytest.raises(ManifestValidationError, match="description is required"):
        load_bundle_from_directory(tmp_path)


def test_load_bundle_from_directory_rejects_invalid_skill_name(
    tmp_path: Path,
) -> None:
    manifest = _default_manifest()
    manifest["skills"] = [{"name": "review--bad", "path": "skills/review--bad"}]
    _write_bundle(
        tmp_path,
        manifest=manifest,
        skill_frontmatter={"description": "Review code changes."},
        skill_path="skills/review--bad",
    )

    with pytest.raises(
        ManifestValidationError,
        match="skill name must contain only lowercase letters, numbers, and single hyphens",
    ):
        load_bundle_from_directory(tmp_path)


def test_load_bundle_from_directory_normalizes_declared_extensions(
    tmp_path: Path,
) -> None:
    manifest = _default_manifest()
    manifest["extensions"] = [{"name": "guardrails", "path": "extensions/guardrails"}]
    _write_bundle(tmp_path, manifest=manifest)
    (tmp_path / "extensions" / "guardrails").mkdir(parents=True)
    (tmp_path / "extensions" / "guardrails" / "index.ts").write_text(
        "export default function () {}\n", encoding="utf-8"
    )

    loaded = load_bundle_from_directory(tmp_path)

    assert [extension.to_dict() for extension in loaded.extensions] == [
        {"name": "guardrails", "source_path": "extensions/guardrails"}
    ]


def test_load_bundle_from_directory_rejects_undeclared_extensions_dir(
    tmp_path: Path,
) -> None:
    _write_bundle(tmp_path)
    (tmp_path / "extensions" / "guardrails").mkdir(parents=True)
    (tmp_path / "extensions" / "guardrails" / "index.ts").write_text(
        "export default function () {}\n", encoding="utf-8"
    )

    with pytest.raises(ManifestValidationError, match="no extensions are declared"):
        load_bundle_from_directory(tmp_path)


def test_load_bundle_from_directory_rejects_undeclared_extension_folder(
    tmp_path: Path,
) -> None:
    manifest = _default_manifest()
    manifest["extensions"] = [{"name": "guardrails", "path": "extensions/guardrails"}]
    _write_bundle(tmp_path, manifest=manifest)
    for name in ("guardrails", "experimental"):
        (tmp_path / "extensions" / name).mkdir(parents=True)
        (tmp_path / "extensions" / name / "index.ts").write_text(
            "export default function () {}\n", encoding="utf-8"
        )

    with pytest.raises(
        ManifestValidationError, match="extension folder is not declared"
    ):
        load_bundle_from_directory(tmp_path)


def test_load_bundle_from_directory_requires_pi_discoverable_extension(
    tmp_path: Path,
) -> None:
    manifest = _default_manifest()
    manifest["extensions"] = [{"name": "guardrails", "path": "extensions/guardrails"}]
    _write_bundle(tmp_path, manifest=manifest)
    (tmp_path / "extensions" / "guardrails").mkdir(parents=True)

    with pytest.raises(ManifestValidationError, match="must contain index.ts"):
        load_bundle_from_directory(tmp_path)


def test_load_bundle_from_directory_rejects_overlong_skill_description(
    tmp_path: Path,
) -> None:
    _write_bundle(
        tmp_path,
        skill_frontmatter={"name": "review", "description": "a" * 1025},
    )

    with pytest.raises(
        ManifestValidationError,
        match="description must be at most 1024 characters",
    ):
        load_bundle_from_directory(tmp_path)
