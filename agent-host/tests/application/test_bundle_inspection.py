from __future__ import annotations

from pathlib import Path

import pytest

from agent_host.application.bundle_inspection import load_bundle_from_directory
from agent_host.application.errors import ManifestValidationError


def _write_bundle(
    root: Path,
    *,
    manifest_text: str,
    skill_text: str,
    skill_path: str = "skills/review",
    include_dockerfile: bool = True,
) -> None:
    (root / "prompts").mkdir(parents=True, exist_ok=True)
    (root / skill_path).mkdir(parents=True, exist_ok=True)
    if include_dockerfile:
        (root / "Dockerfile").write_text("FROM node:20-bookworm\n", encoding="utf-8")
    (root / "prompts" / "system.md").write_text("System prompt.\n", encoding="utf-8")
    (root / skill_path / "SKILL.md").write_text(skill_text, encoding="utf-8")
    (root / "dari.yml").write_text(manifest_text, encoding="utf-8")


def test_load_bundle_from_directory_accepts_omitted_runtime_block(
    tmp_path: Path,
) -> None:
    _write_bundle(
        tmp_path,
        manifest_text=(
            "\n".join(
                [
                    "name: support-agent",
                    "harness: pi",
                    "instructions:",
                    "  system: prompts/system.md",
                    "skills:",
                    "  - name: review",
                    "    path: skills/review",
                ]
            )
            + "\n"
        ),
        skill_text=(
            "\n".join(
                [
                    "---",
                    "name: review",
                    "description: Review code changes.",
                    "---",
                    "",
                    "Review.",
                ]
            )
            + "\n"
        ),
        include_dockerfile=False,
    )

    manifest = load_bundle_from_directory(tmp_path)

    assert manifest.runtime is not None
    assert manifest.runtime.dockerfile is None


def test_load_bundle_from_directory_normalizes_declared_skills(
    tmp_path: Path,
) -> None:
    _write_bundle(
        tmp_path,
        manifest_text=(
            "\n".join(
                [
                    "name: support-agent",
                    "harness: pi",
                    "instructions:",
                    "  system: prompts/system.md",
                    "runtime:",
                    "  dockerfile: Dockerfile",
                    "skills:",
                    "  - name: review",
                    "    path: skills/review",
                ]
            )
            + "\n"
        ),
        skill_text=(
            "\n".join(
                [
                    "---",
                    "name: review",
                    "description: Review code changes.",
                    "disable-model-invocation: true",
                    "metadata:",
                    "  topic: review",
                    "---",
                    "",
                    "Review the current code changes.",
                ]
            )
            + "\n"
        ),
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
        manifest_text=(
            "\n".join(
                [
                    "name: support-agent",
                    "harness: pi",
                    "instructions:",
                    "  system: prompts/system.md",
                    "runtime:",
                    "  dockerfile: Dockerfile",
                    "skills:",
                    "  - name: review",
                    "    path: skills/review",
                ]
            )
            + "\n"
        ),
        skill_text=(
            "\n".join(
                [
                    "---",
                    "description: Review code changes.",
                    "---",
                    "",
                    "Review the current code changes.",
                ]
            )
            + "\n"
        ),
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
        manifest_text=(
            "\n".join(
                [
                    "name: support-agent",
                    "harness: pi",
                    "instructions:",
                    "  system: prompts/system.md",
                    "runtime:",
                    "  dockerfile: Dockerfile",
                    "skills:",
                    "  - name: review",
                    "    path: skills/review",
                ]
            )
            + "\n"
        ),
        skill_text=(
            "\n".join(
                [
                    "---",
                    "name: review",
                    "description: Review code changes.",
                    "disable_model_invocation: true",
                    "allowed-tools: read",
                    "---",
                    "",
                    "Review the current code changes.",
                ]
            )
            + "\n"
        ),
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
    ("manifest_lines", "error_fragment"),
    [
        (
            [
                "skills:",
                "  - name: review",
                "    path: skills/review",
                "  - name: review",
                "    path: skills/other-review",
            ],
            "duplicate declared skill name",
        ),
        (
            [
                "skills:",
                "  - name: review",
                "    path: skills/review",
                "  - name: review-two",
                "    path: skills/review",
            ],
            "duplicate declared skill path",
        ),
    ],
)
def test_load_bundle_from_directory_rejects_duplicate_declared_skills(
    tmp_path: Path,
    manifest_lines: list[str],
    error_fragment: str,
) -> None:
    _write_bundle(
        tmp_path,
        manifest_text=(
            "\n".join(
                [
                    "name: support-agent",
                    "harness: pi",
                    "instructions:",
                    "  system: prompts/system.md",
                    "runtime:",
                    "  dockerfile: Dockerfile",
                    *manifest_lines,
                ]
            )
            + "\n"
        ),
        skill_text=(
            "\n".join(
                [
                    "---",
                    "name: review",
                    "description: Review code changes.",
                    "---",
                    "",
                    "Review the current code changes.",
                ]
            )
            + "\n"
        ),
    )

    with pytest.raises(ManifestValidationError, match=error_fragment):
        load_bundle_from_directory(tmp_path)


def test_load_bundle_from_directory_rejects_skill_name_mismatch(
    tmp_path: Path,
) -> None:
    _write_bundle(
        tmp_path,
        manifest_text=(
            "\n".join(
                [
                    "name: support-agent",
                    "harness: pi",
                    "instructions:",
                    "  system: prompts/system.md",
                    "runtime:",
                    "  dockerfile: Dockerfile",
                    "skills:",
                    "  - name: review",
                    "    path: skills/review",
                ]
            )
            + "\n"
        ),
        skill_text=(
            "\n".join(
                [
                    "---",
                    "name: reviewer",
                    "description: Review code changes.",
                    "---",
                    "",
                    "Review the current code changes.",
                ]
            )
            + "\n"
        ),
    )

    with pytest.raises(
        ManifestValidationError, match="skill name must match parent directory name"
    ):
        load_bundle_from_directory(tmp_path)


def test_load_bundle_from_directory_rejects_skill_name_that_mismatches_directory(
    tmp_path: Path,
) -> None:
    _write_bundle(
        tmp_path,
        manifest_text=(
            "\n".join(
                [
                    "name: support-agent",
                    "harness: pi",
                    "instructions:",
                    "  system: prompts/system.md",
                    "runtime:",
                    "  dockerfile: Dockerfile",
                    "skills:",
                    "  - name: reviewer",
                    "    path: skills/review",
                ]
            )
            + "\n"
        ),
        skill_text=(
            "\n".join(
                [
                    "---",
                    "name: reviewer",
                    "description: Review code changes.",
                    "---",
                    "",
                    "Review the current code changes.",
                ]
            )
            + "\n"
        ),
    )

    with pytest.raises(
        ManifestValidationError, match="must match parent directory name"
    ):
        load_bundle_from_directory(tmp_path)


def test_load_bundle_from_directory_requires_skill_description(
    tmp_path: Path,
) -> None:
    _write_bundle(
        tmp_path,
        manifest_text=(
            "\n".join(
                [
                    "name: support-agent",
                    "harness: pi",
                    "instructions:",
                    "  system: prompts/system.md",
                    "runtime:",
                    "  dockerfile: Dockerfile",
                    "skills:",
                    "  - name: review",
                    "    path: skills/review",
                ]
            )
            + "\n"
        ),
        skill_text="Review the current code changes.\n",
    )

    with pytest.raises(ManifestValidationError, match="description is required"):
        load_bundle_from_directory(tmp_path)


def test_load_bundle_from_directory_rejects_invalid_skill_name(
    tmp_path: Path,
) -> None:
    _write_bundle(
        tmp_path,
        manifest_text=(
            "\n".join(
                [
                    "name: support-agent",
                    "harness: pi",
                    "instructions:",
                    "  system: prompts/system.md",
                    "runtime:",
                    "  dockerfile: Dockerfile",
                    "skills:",
                    "  - name: review--bad",
                    "    path: skills/review--bad",
                ]
            )
            + "\n"
        ),
        skill_text=(
            "\n".join(
                [
                    "---",
                    "description: Review code changes.",
                    "---",
                    "",
                    "Review the current code changes.",
                ]
            )
            + "\n"
        ),
        skill_path="skills/review--bad",
    )

    with pytest.raises(
        ManifestValidationError,
        match="skill name must contain only lowercase letters, numbers, and single hyphens",
    ):
        load_bundle_from_directory(tmp_path)


def test_load_bundle_from_directory_rejects_overlong_skill_description(
    tmp_path: Path,
) -> None:
    _write_bundle(
        tmp_path,
        manifest_text=(
            "\n".join(
                [
                    "name: support-agent",
                    "harness: pi",
                    "instructions:",
                    "  system: prompts/system.md",
                    "runtime:",
                    "  dockerfile: Dockerfile",
                    "skills:",
                    "  - name: review",
                    "    path: skills/review",
                ]
            )
            + "\n"
        ),
        skill_text=(
            "\n".join(
                [
                    "---",
                    "name: review",
                    f"description: {'a' * 1025}",
                    "---",
                    "",
                    "Review the current code changes.",
                ]
            )
            + "\n"
        ),
    )

    with pytest.raises(
        ManifestValidationError,
        match="description must be at most 1024 characters",
    ):
        load_bundle_from_directory(tmp_path)
