"""Source bundle inspection for Flue project publishes."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path, PurePosixPath
import posixpath
import tarfile
from tempfile import TemporaryDirectory
from typing import Any, Mapping

import yaml

from agent_host.contracts import AgentManifest
from agent_host.contracts.helpers.diagnostic_fields import (
    coerce_optional_environment_variable_name_field,
)
from .errors import ManifestValidationError


@dataclass(frozen=True)
class LoadedBundle:
    """Normalized bundle data plus resolved runtime content."""

    manifest: AgentManifest
    system_prompt: str
    agents_md: str | None = None


def load_bundle_from_archive_bytes(archive_bytes: bytes) -> AgentManifest:
    """Load and normalize one uploaded source bundle archive."""
    return load_bundle_details_from_archive_bytes(archive_bytes).manifest


def load_bundle_details_from_archive_bytes(archive_bytes: bytes) -> LoadedBundle:
    """Load one uploaded source bundle archive plus resolved runtime content."""
    with TemporaryDirectory(prefix="agent-host-bundle-") as temp_dir:
        archive_path = Path(temp_dir) / "bundle.tar.gz"
        archive_path.write_bytes(archive_bytes)
        return load_bundle_details_from_archive_path(archive_path)


def load_bundle_details_from_archive_path(archive_path: Path) -> LoadedBundle:
    """Load bundle details by reading only the root manifest from a tarball."""
    manifest_text: str | None = None
    with tarfile.open(archive_path, mode="r:gz") as archive:
        for member in archive:
            path = _validate_archive_member_for_manifest_inspection(member)
            if path != "dari.yml" or not member.isfile():
                continue
            if manifest_text is not None:
                raise ManifestValidationError(
                    "Source bundle contains duplicate dari.yml."
                )
            extracted = archive.extractfile(member)
            if extracted is None:
                raise ManifestValidationError(
                    "Source bundle dari.yml had no file payload."
                )
            with extracted:
                manifest_text = extracted.read().decode("utf-8")
    if manifest_text is None:
        raise ManifestValidationError("Source bundle is missing repo-root dari.yml.")
    return load_bundle_details_from_manifest_text(
        manifest_text,
        Path("dari.yml"),
        repo_root=Path("."),
    )


def load_bundle_from_directory(repo_root: Path) -> AgentManifest:
    """Load and normalize one source bundle checkout on disk."""
    return load_bundle_details_from_directory(repo_root).manifest


def load_bundle_details_from_directory(repo_root: Path) -> LoadedBundle:
    """Load a Flue project bundle from disk."""
    manifest_path = repo_root / "dari.yml"
    try:
        raw_text = manifest_path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise ManifestValidationError(
            "Source bundle is missing repo-root dari.yml."
        ) from exc
    return load_bundle_details_from_manifest_text(
        raw_text,
        manifest_path,
        repo_root=repo_root,
    )


def load_bundle_details_from_manifest_text(
    raw_text: str,
    manifest_path: Path,
    *,
    repo_root: Path,
) -> LoadedBundle:
    """Load bundle details from a root dari.yml payload."""
    data = _load_yaml_mapping(raw_text, manifest_path)
    issues: list[str] = []
    from .agent_packaging.flue_project.inspection import (
        load_flue_project_bundle_details,
    )

    return load_flue_project_bundle_details(repo_root, data, issues)


def _validate_archive_member_for_manifest_inspection(member: tarfile.TarInfo) -> str:
    normalized = PurePosixPath(member.name)
    if normalized.is_absolute() or ".." in normalized.parts:
        raise ManifestValidationError(f"Invalid archive member path {member.name!r}.")
    path = posixpath.normpath(normalized.as_posix())
    if not path or path == ".":
        raise ManifestValidationError(f"Invalid archive member path {member.name!r}.")

    if member.issym() or member.islnk():
        link_target = PurePosixPath(member.linkname)
        if not member.linkname or link_target.is_absolute():
            raise ManifestValidationError(
                f"Archive link {member.name!r} points outside the project."
            )
        resolved = posixpath.normpath(
            posixpath.join(PurePosixPath(path).parent.as_posix(), member.linkname)
        )
        if resolved in {"", "."} or resolved == ".." or resolved.startswith("../"):
            raise ManifestValidationError(
                f"Archive link {member.name!r} points outside the project."
            )
        return path

    if not (member.isfile() or member.isdir()):
        raise ManifestValidationError(
            f"Archive member {member.name!r} must be a regular file or directory."
        )
    return path


def _load_yaml_mapping(raw_text: str, manifest_path: Path) -> dict[str, Any]:
    try:
        loaded = yaml.safe_load(raw_text)
    except yaml.YAMLError as exc:
        raise ManifestValidationError(
            f"Flue project manifest {manifest_path} contained invalid YAML: {exc}"
        ) from exc
    if loaded is None and yaml.compose(raw_text) is None:
        loaded = {}
    if not isinstance(loaded, dict):
        raise ManifestValidationError(
            "Flue project manifest must be a top-level mapping."
        )
    return dict(loaded)


def _report_unknown_keys(
    mapping: Mapping[str, Any],
    allowed: set[str],
    issues: list[str],
    *,
    prefix: str,
) -> None:
    for key in sorted(mapping, key=str):
        if key not in allowed:
            path = f"{prefix}.{key}" if prefix else str(key)
            issues.append(f"{path}: unsupported field")


def _parse_sandbox_env(value: Any, issues: list[str]) -> dict[str, str]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        issues.append("sandbox.env: expected a mapping")
        return {}

    env: dict[str, str] = {}
    for raw_name, raw_value in value.items():
        if not isinstance(raw_name, str):
            issues.append("sandbox.env: expected string keys")
            continue
        name = coerce_optional_environment_variable_name_field(
            raw_name,
            f"sandbox.env.{raw_name}",
            issues,
            expected_label="name",
        )
        if name is None:
            continue
        if not isinstance(raw_value, str):
            issues.append(f"sandbox.env.{raw_name}: expected a string value")
            continue
        env[name] = raw_value
    return env


def _parse_sandbox_secrets(value: Any, issues: list[str]) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        issues.append(
            "sandbox.secrets: expected a list of secret names; "
            "secret values must not live in the manifest"
        )
        return []

    secrets: list[str] = []
    seen: set[str] = set()
    for index, item in enumerate(value):
        name = coerce_optional_environment_variable_name_field(
            item,
            f"sandbox.secrets[{index}]",
            issues,
            expected_label="secret name",
        )
        if name is None:
            continue
        if name in seen:
            issues.append(f"sandbox.secrets[{index}]: duplicate secret name {name!r}")
            continue
        seen.add(name)
        secrets.append(name)
    return secrets
