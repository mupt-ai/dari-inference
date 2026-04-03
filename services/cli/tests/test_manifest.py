from __future__ import annotations

import pytest

from dari_cli.manifest import ManifestValidationError, load_manifest, parse_manifest_text


def test_load_manifest_parses_documented_sections(tmp_path) -> None:
    manifest_path = tmp_path / "dari.yml"
    manifest_path.write_text(
        "\n".join(
            [
                "name: support-agent",
                "sdk: openai-agents",
                "entrypoint: agent.py:agent",
                "",
                "runtime:",
                "  language: python",
                "  version: '3.11'",
                "  timeout_seconds: 1800",
                "",
                "retries:",
                "  max_attempts: 3",
                "",
                "secrets:",
                "  - OPENAI_API_KEY",
                "  - INTERNAL_API_TOKEN",
                "",
                "env:",
                "  APP_ENV: production",
            ]
        ),
        encoding="utf-8",
    )

    manifest = load_manifest(tmp_path)

    assert manifest.to_dict() == {
        "name": "support-agent",
        "sdk": "openai-agents",
        "entrypoint": "agent.py:agent",
        "runtime": {
            "language": "python",
            "version": "3.11",
            "timeout_seconds": 1800,
        },
        "retries": {"max_attempts": 3},
        "secrets": ["OPENAI_API_KEY", "INTERNAL_API_TOKEN"],
        "env": {"APP_ENV": "production"},
    }


def test_missing_required_fields_report_field_paths() -> None:
    with pytest.raises(ManifestValidationError) as exc_info:
        parse_manifest_text("runtime:\n  language: python\n")

    message = str(exc_info.value)
    assert "name: field is required" in message
    assert "sdk: field is required" in message
    assert "entrypoint: field is required" in message


def test_invalid_secret_shape_is_rejected_as_value_storage() -> None:
    with pytest.raises(ManifestValidationError) as exc_info:
        parse_manifest_text(
            "\n".join(
                [
                    "name: support-agent",
                    "sdk: opencode",
                    "entrypoint: src/agent.ts:agent",
                    "secrets:",
                    "  OPENAI_API_KEY: sk-live-not-allowed",
                ]
            )
        )

    assert (
        "secrets: expected a list of secret names; secret values must not live in the manifest"
        in str(exc_info.value)
    )


def test_unknown_fields_and_invalid_entrypoint_are_reported() -> None:
    with pytest.raises(ManifestValidationError) as exc_info:
        parse_manifest_text(
            "\n".join(
                [
                    "name: support-agent",
                    "sdk: opencode",
                    "entrypoint: src/agent.ts",
                    "browser:",
                    "  enabled: true",
                ]
            )
        )

    message = str(exc_info.value)
    assert "browser: unsupported field" in message
    assert "entrypoint: expected a '<module-or-path>:<export>' reference" in message
