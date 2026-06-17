"""Flue project source-bundle inspection path."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping

from agent_host.contracts import AgentManifest, ManifestHarness, ManifestSandbox
from agent_host.contracts.helpers.diagnostic_fields import (
    require_non_empty_string_field,
)
from agent_host.domain import ExecutionBackendProvider

from ...bundle_inspection import (
    LoadedBundle,
    _parse_sandbox_env,
    _parse_sandbox_secrets,
    _report_unknown_keys,
)
from ...errors import ManifestValidationError


FLUE_TOP_LEVEL_FIELDS = {"name", "sandbox"}
FLUE_SANDBOX_FIELDS = {"env", "secrets"}


def load_flue_project_bundle_details(
    repo_root: Path,
    data: Mapping[str, Any],
    issues: list[str],
) -> LoadedBundle:
    """Load the supported Flue project packaging path."""
    del repo_root
    _report_unknown_keys(
        data, FLUE_TOP_LEVEL_FIELDS | {"entrypoint"}, issues, prefix=""
    )
    if "entrypoint" in data:
        issues.append(
            "entrypoint: agent-level entrypoints are not supported for Flue projects"
        )

    name = require_non_empty_string_field(data, "name", issues)
    sandbox = _parse_flue_sandbox(data.get("sandbox"), issues)

    if issues:
        raise ManifestValidationError(
            "Flue project bundle validation failed:\n- " + "\n- ".join(issues)
        )

    return LoadedBundle(
        manifest=AgentManifest(
            name=name,
            harness=ManifestHarness(kind="flue", protocol="dari-runtime-v1"),
            sandbox=sandbox,
        ),
        system_prompt="",
        agents_md=None,
    )


def _parse_flue_sandbox(value: Any, issues: list[str]) -> ManifestSandbox | None:
    if value is None:
        return None
    if not isinstance(value, Mapping):
        issues.append("sandbox: expected a mapping")
        return None
    _report_unknown_keys(value, FLUE_SANDBOX_FIELDS, issues, prefix="sandbox")
    env = _parse_sandbox_env(value.get("env"), issues)
    secrets = tuple(_parse_sandbox_secrets(value.get("secrets"), issues))
    if not env and not secrets:
        return None
    return ManifestSandbox(
        provider=ExecutionBackendProvider.E2B,
        env=env,
        secrets=secrets,
    )
