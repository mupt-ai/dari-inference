from __future__ import annotations

import io
import tarfile

import pytest

from agent_host.contracts import AgentManifest, BundleSkill, CustomTool
from agent_host.execution.external_custom_tools import (
    _read_schema,
    build_external_custom_tools,
)
from agent_host.execution.managed_custom_tools import build_managed_custom_tools
from agent_host.execution.managed_skills import (
    _strip_markdown_frontmatter,
    build_managed_skills,
)


def _archive(files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for path, data in files.items():
            info = tarfile.TarInfo(path)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


def _external_tool(**overrides: object) -> CustomTool:
    payload = {
        "name": "external_search",
        "source_name": "external_search",
        "source_path": "tools/external_search",
        "description": "Search externally",
        "input_schema": "tools/external_search/input.schema.json",
        "execution_mode": "external",
    }
    payload.update(overrides)
    return CustomTool(**payload)  # type: ignore[arg-type]


def _main_tool(**overrides: object) -> CustomTool:
    payload = {
        "name": "repo_search",
        "source_name": "repo_search",
        "source_path": "tools/repo_search",
        "description": "Search the repo",
        "input_schema": "tools/repo_search/input.schema.json",
        "runtime": "python",
        "handler": "tools/repo_search/handler.py:main",
        "execution_mode": "main",
    }
    payload.update(overrides)
    return CustomTool(**payload)  # type: ignore[arg-type]


def _skill(**overrides: object) -> BundleSkill:
    payload = {
        "name": "review",
        "source_path": "skills/review",
        "skill_file": "skills/review/SKILL.md",
        "description": "Review code",
    }
    payload.update(overrides)
    return BundleSkill(**payload)  # type: ignore[arg-type]


def test_custom_tool_builders_return_empty_when_manifest_has_no_matching_tools() -> None:
    archive_bytes = _archive({})
    manifest = AgentManifest()

    assert (
        build_external_custom_tools(
            source_archive_bytes=archive_bytes,
            manifest=manifest,
        )
        == ()
    )
    assert (
        build_managed_custom_tools(
            source_archive_bytes=archive_bytes,
            manifest=manifest,
        )
        == ()
    )
    assert build_managed_skills(source_archive_bytes=archive_bytes, manifest=manifest) == ()


def test_external_custom_tools_read_inline_and_file_schemas() -> None:
    archive_bytes = _archive(
        {
            "tools/external_search/output.schema.json": b'{"type":"object"}',
        }
    )
    manifest = AgentManifest(
        custom_tools=(
            _external_tool(
                input_schema=None,
                input_schema_json={"type": "object"},
                output_schema="tools/external_search/output.schema.json",
            ),
        )
    )

    (registration,) = build_external_custom_tools(
        source_archive_bytes=archive_bytes,
        manifest=manifest,
    )

    assert registration.name == "external_search"
    assert registration.input_schema_json == {"type": "object"}
    assert registration.output_schema_json == {"type": "object"}


def test_external_custom_tools_require_an_input_schema() -> None:
    manifest = AgentManifest(
        custom_tools=(
            _external_tool(input_schema=None, input_schema_json=None),
        )
    )

    with pytest.raises(RuntimeError, match="did not declare an input schema"):
        build_external_custom_tools(source_archive_bytes=_archive({}), manifest=manifest)


@pytest.mark.parametrize(
    ("files", "message"),
    [
        ({}, "was missing"),
        ({"tools/external_search/input.schema.json": b"not-json"}, "valid JSON"),
        ({"tools/external_search/input.schema.json": b"[]"}, "JSON object"),
    ],
)
def test_read_schema_validates_schema_files(
    tmp_path,
    files: dict[str, bytes],
    message: str,
) -> None:
    for relative, data in files.items():
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    with pytest.raises(RuntimeError, match=message):
        _read_schema(
            tmp_path / "tools/external_search/input.schema.json",
            tool_name="external_search",
            schema_label="input schema",
            schema_path="tools/external_search/input.schema.json",
        )


def test_managed_custom_tools_read_inline_schema_and_retry_policy() -> None:
    manifest = AgentManifest(
        custom_tools=(
            _main_tool(
                input_schema=None,
                input_schema_json={"type": "object"},
                retries=2,
            ),
        )
    )

    (registration,) = build_managed_custom_tools(
        source_archive_bytes=_archive({}),
        manifest=manifest,
    )

    assert registration.name == "repo_search"
    assert registration.input_schema_json == {"type": "object"}
    assert registration.retries == 2


@pytest.mark.parametrize(
    ("tool", "files", "message"),
    [
        (_main_tool(input_schema=None, input_schema_json=None), {}, "did not declare"),
        (_main_tool(), {}, "was missing"),
        (
            _main_tool(),
            {"tools/repo_search/input.schema.json": b"not-json"},
            "valid JSON",
        ),
        (
            _main_tool(),
            {"tools/repo_search/input.schema.json": b"[]"},
            "JSON object",
        ),
    ],
)
def test_managed_custom_tools_validate_schema_files(
    tool: CustomTool,
    files: dict[str, bytes],
    message: str,
) -> None:
    manifest = AgentManifest(custom_tools=(tool,))

    with pytest.raises(RuntimeError, match=message):
        build_managed_custom_tools(
            source_archive_bytes=_archive(files),
            manifest=manifest,
        )


def test_managed_skills_strip_frontmatter_and_build_payload() -> None:
    archive_bytes = _archive(
        {
            "skills/review/SKILL.md": (
                b"---\ntitle: Review\n---\nUse this skill.\n"
            ),
        }
    )
    manifest = AgentManifest(skills=(_skill(disable_model_invocation=True),))

    (registration,) = build_managed_skills(
        source_archive_bytes=archive_bytes,
        manifest=manifest,
    )

    assert registration.name == "review"
    assert registration.content == "Use this skill."
    assert registration.disable_model_invocation is True
    assert registration.location.endswith("/skills/review/SKILL.md")


def test_managed_skills_validate_skill_files() -> None:
    manifest = AgentManifest(skills=(_skill(),))

    with pytest.raises(RuntimeError, match="was missing"):
        build_managed_skills(source_archive_bytes=_archive({}), manifest=manifest)

    with pytest.raises(RuntimeError, match="valid UTF-8"):
        build_managed_skills(
            source_archive_bytes=_archive({"skills/review/SKILL.md": b"\xff"}),
            manifest=manifest,
        )


def test_strip_markdown_frontmatter_handles_plain_and_unclosed_blocks() -> None:
    assert _strip_markdown_frontmatter(" plain text ") == "plain text"
    assert _strip_markdown_frontmatter("---\ntitle: bad\nbody") == "---\ntitle: bad\nbody"
