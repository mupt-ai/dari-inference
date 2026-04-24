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


def test_load_bundle_from_directory_accepts_omitted_sandbox_dockerfile(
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
                    "sandbox:",
                    "  provider: e2b",
                    "  provider_api_key_secret: E2B_API_KEY",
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

    assert manifest.sandbox is not None
    assert manifest.sandbox.dockerfile is None


def test_load_bundle_from_directory_accepts_sandbox_resources(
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
                    "sandbox:",
                    "  provider: e2b",
                    "  provider_api_key_secret: E2B_API_KEY",
                    "  dockerfile: Dockerfile",
                    "  env:",
                    "    APP_ENV: production",
                    "  secrets:",
                    "    - INTERNAL_API_TOKEN",
                    "  resources:",
                    "    cpu: 4",
                    "    memory_mb: 8192",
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
    )

    manifest = load_bundle_from_directory(tmp_path)

    assert manifest.sandbox is not None
    assert manifest.sandbox.dockerfile == "Dockerfile"
    assert manifest.sandbox.env == {"APP_ENV": "production"}
    assert manifest.sandbox.secrets == ("INTERNAL_API_TOKEN",)
    assert manifest.sandbox.resources is not None
    assert manifest.sandbox.resources.cpu == 4
    assert manifest.sandbox.resources.memory_mb == 8192


def test_load_bundle_from_directory_accepts_non_default_dockerfile_path(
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
                    "sandbox:",
                    "  provider: e2b",
                    "  provider_api_key_secret: E2B_API_KEY",
                    "  dockerfile: docker/Dockerfile.prod",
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
    (tmp_path / "docker").mkdir()
    (tmp_path / "docker" / "Dockerfile.prod").write_text(
        "FROM node:20-bookworm\n", encoding="utf-8"
    )

    manifest = load_bundle_from_directory(tmp_path)

    assert manifest.sandbox is not None
    assert manifest.sandbox.dockerfile == "docker/Dockerfile.prod"


def test_load_bundle_from_directory_rejects_dockerfile_path_outside_bundle(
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
                    "sandbox:",
                    "  provider: e2b",
                    "  provider_api_key_secret: E2B_API_KEY",
                    "  dockerfile: ../outside/Dockerfile",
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

    with pytest.raises(
        ManifestValidationError,
        match="sandbox.dockerfile",
    ):
        load_bundle_from_directory(tmp_path)


def test_load_bundle_from_directory_rejects_missing_dockerfile_file(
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
                    "sandbox:",
                    "  provider: e2b",
                    "  provider_api_key_secret: E2B_API_KEY",
                    "  dockerfile: missing/Dockerfile",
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

    with pytest.raises(
        ManifestValidationError,
        match="does not exist in the bundle",
    ):
        load_bundle_from_directory(tmp_path)


def test_load_bundle_from_directory_rejects_top_level_runtime(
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
                    "sandbox:",
                    "  provider: e2b",
                    "  provider_api_key_secret: E2B_API_KEY",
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
    )

    with pytest.raises(
        ManifestValidationError,
        match="top-level 'runtime' is no longer supported",
    ):
        load_bundle_from_directory(tmp_path)


def test_load_bundle_from_directory_rejects_top_level_env_and_secrets(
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
                    "env:",
                    "  APP_ENV: production",
                    "secrets:",
                    "  - INTERNAL_API_TOKEN",
                    "sandbox:",
                    "  provider: e2b",
                    "  provider_api_key_secret: E2B_API_KEY",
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
                    "---",
                    "",
                    "Review.",
                ]
            )
            + "\n"
        ),
    )

    with pytest.raises(ManifestValidationError) as exc_info:
        load_bundle_from_directory(tmp_path)

    message = str(exc_info.value)
    assert "top-level 'env' is no longer supported" in message
    assert "top-level 'secrets' is no longer supported" in message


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
                    "sandbox:",
                    "  provider: e2b",
                    "  provider_api_key_secret: E2B_API_KEY",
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
                    "sandbox:",
                    "  provider: e2b",
                    "  provider_api_key_secret: E2B_API_KEY",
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
                    "sandbox:",
                    "  provider: e2b",
                    "  provider_api_key_secret: E2B_API_KEY",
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
                    "sandbox:",
                    "  provider: e2b",
                    "  provider_api_key_secret: E2B_API_KEY",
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
                    "sandbox:",
                    "  provider: e2b",
                    "  provider_api_key_secret: E2B_API_KEY",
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
                    "sandbox:",
                    "  provider: e2b",
                    "  provider_api_key_secret: E2B_API_KEY",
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
                    "sandbox:",
                    "  provider: e2b",
                    "  provider_api_key_secret: E2B_API_KEY",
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
                    "sandbox:",
                    "  provider: e2b",
                    "  provider_api_key_secret: E2B_API_KEY",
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
                    "sandbox:",
                    "  provider: e2b",
                    "  provider_api_key_secret: E2B_API_KEY",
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
