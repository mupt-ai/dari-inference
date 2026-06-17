from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from agent_host.application.bundle_inspection import (
    load_bundle_details_from_directory,
    load_bundle_from_directory,
)
from agent_host.application.errors import ManifestValidationError


def _write_bundle(root: Path, manifest: dict[str, Any]) -> None:
    (root / "dari.yml").write_text(
        yaml.safe_dump(manifest, sort_keys=False),
        encoding="utf-8",
    )


def _manifest(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {"name": "support-agent"}
    payload.update(overrides)
    return payload


def test_load_bundle_from_directory_defaults_to_flue(tmp_path: Path) -> None:
    _write_bundle(tmp_path, _manifest())

    loaded = load_bundle_from_directory(tmp_path)

    assert loaded.name == "support-agent"
    assert loaded.harness is not None
    assert loaded.harness.kind == "flue"
    assert loaded.harness.flue is None
    assert loaded.instructions is None
    assert loaded.llm is None
    assert loaded.built_in_tools == ()
    assert loaded.custom_tools == ()
    assert loaded.skills == ()
    assert loaded.extensions == ()


@pytest.mark.parametrize(
    "manifest, expected",
    [
        (_manifest(harness="flue"), "harness: unsupported field"),
        (
            _manifest(
                harness={
                    "kind": "flue",
                    "protocol": "dari-runtime-v1",
                    "flue": {"agent": "chat"},
                },
            ),
            "harness: unsupported field",
        ),
        (_manifest(flue={"agent": "chat"}), "flue: unsupported field"),
    ],
)
def test_load_bundle_from_directory_rejects_explicit_flue_harness_config(
    tmp_path: Path,
    manifest: dict[str, Any],
    expected: str,
) -> None:
    _write_bundle(tmp_path, manifest)

    with pytest.raises(ManifestValidationError, match=expected):
        load_bundle_from_directory(tmp_path)


def test_load_bundle_from_directory_accepts_runtime_sandbox_env_and_secrets(
    tmp_path: Path,
) -> None:
    _write_bundle(
        tmp_path,
        _manifest(
            sandbox={
                "env": {"NODE_ENV": "production"},
                "secrets": ["OPENROUTER_API_KEY"],
            },
        ),
    )

    loaded = load_bundle_from_directory(tmp_path)

    assert loaded.sandbox is not None
    assert loaded.sandbox.env == {"NODE_ENV": "production"}
    assert loaded.sandbox.secrets == ("OPENROUTER_API_KEY",)


@pytest.mark.parametrize(
    "field, value",
    [
        ("provider", "e2b"),
        ("provider_api_key_secret", "E2B_API_KEY"),
        ("dockerfile", "Dockerfile"),
        ("resources", {"cpu": 2}),
        ("runtimes", {"node": "22"}),
        ("packages", {"apt": ["git"]}),
        ("setup", {"script": "setup.sh"}),
        ("internet_access", True),
        ("storage_mount_path", "/workspace"),
        ("storage_binding", "workspace"),
    ],
)
def test_load_bundle_from_directory_rejects_ignored_sandbox_fields(
    tmp_path: Path,
    field: str,
    value: Any,
) -> None:
    _write_bundle(tmp_path, _manifest(sandbox={field: value}))

    with pytest.raises(
        ManifestValidationError, match=f"sandbox.{field}: unsupported field"
    ):
        load_bundle_from_directory(tmp_path)


@pytest.mark.parametrize(
    "field",
    [
        "built_in_tools",
        "custom_tools",
        "extensions",
        "instructions",
        "llm",
        "model_backend",
        "routing",
        "skills",
    ],
)
def test_load_bundle_from_directory_rejects_dari_agent_fields(
    tmp_path: Path,
    field: str,
) -> None:
    values: dict[str, Any] = {
        "built_in_tools": [],
        "custom_tools": [],
        "extensions": [],
        "instructions": {"system": "prompts/system.md"},
        "llm": {"model": "openai/gpt-5.5"},
        "model_backend": {"router_id": "rtr_123"},
        "routing": {"router_id": "rtr_123"},
        "skills": [],
    }
    _write_bundle(tmp_path, _manifest(**{field: values[field]}))

    with pytest.raises(ManifestValidationError) as excinfo:
        load_bundle_from_directory(tmp_path)

    assert f"{field}: unsupported field" in str(excinfo.value)


def test_load_bundle_from_directory_rejects_unknown_top_level_fields(
    tmp_path: Path,
) -> None:
    _write_bundle(tmp_path, _manifest(tools=[]))

    with pytest.raises(ManifestValidationError, match="tools: unsupported field"):
        load_bundle_from_directory(tmp_path)


def test_load_bundle_details_rejects_invalid_sandbox_block(tmp_path: Path) -> None:
    _write_bundle(tmp_path, _manifest(sandbox={"env": [], "secrets": {}}))

    with pytest.raises(ManifestValidationError) as excinfo:
        load_bundle_details_from_directory(tmp_path)

    message = str(excinfo.value)
    assert "sandbox.env: expected a mapping" in message
    assert "sandbox.secrets: expected a list of secret names" in message
