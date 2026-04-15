"""Managed bundle inspection for uploaded source snapshots."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path, PurePosixPath
import re
from tempfile import TemporaryDirectory
from typing import Any, Literal, Mapping

import yaml

from agent_host.contracts import (
    AgentManifest,
    BundleInstructions,
    BuiltInTool,
    CustomTool,
    ManifestLlm,
    ManifestRuntime,
    ManifestSandbox,
)
from agent_host.domain import ExecutionBackendProvider
from agent_host.execution import extract_source_snapshot_archive

from .errors import ManifestValidationError

SUPPORTED_HARNESSES = ("pi",)
ENVIRONMENT_VARIABLE_NAME_PATTERN = re.compile(r"^[A-Z_][A-Z0-9_]*$")
TOP_LEVEL_FIELDS = {
    "name",
    "harness",
    "instructions",
    "runtime",
    "sandbox",
    "llm",
    "tools",
    "secrets",
    "env",
}
INSTRUCTIONS_FIELDS = {"system"}
RUNTIME_FIELDS = {"dockerfile"}
SANDBOX_FIELDS = {"provider", "provider_api_key_secret"}
LLM_FIELDS = {"model", "base_url", "api_key_secret"}
ROOT_TOOL_FIELDS = {"name", "path", "kind"}
TOOL_FIELDS = {
    "name",
    "description",
    "input_schema",
    "output_schema",
    "runtime",
    "handler",
    "retries",
    "timeout_seconds",
}
ROOT_TOOL_KINDS = ("main", "ephemeral")
OPENAI_API_KEY_ENV_NAME = "OPENAI_API_KEY"


@dataclass(frozen=True)
class RootToolOverride:
    """One root tool entry before normalization."""

    name: str
    kind: Literal["main", "ephemeral"]
    path: str | None = None


@dataclass(frozen=True)
class DiscoveredTool:
    """One discovered custom tool from the uploaded bundle."""

    source_name: str
    source_path: str
    description: str
    input_schema: str
    runtime: Literal["typescript", "python"]
    handler: str
    output_schema: str | None = None
    retries: int | None = None
    timeout_seconds: int | None = None


@dataclass(frozen=True)
class LoadedBundle:
    """Normalized bundle data plus resolved instruction content."""

    manifest: AgentManifest
    system_prompt: str


def load_bundle_from_archive_bytes(archive_bytes: bytes) -> AgentManifest:
    """Load and normalize one uploaded managed bundle archive."""
    return load_bundle_details_from_archive_bytes(archive_bytes).manifest


def load_bundle_details_from_archive_bytes(archive_bytes: bytes) -> LoadedBundle:
    """Load one uploaded managed bundle archive plus resolved prompt content."""
    with TemporaryDirectory(prefix="agent-host-bundle-") as temp_dir:
        temp_root = Path(temp_dir)
        archive_path = temp_root / "bundle.tar.gz"
        archive_path.write_bytes(archive_bytes)
        bundle_root = temp_root / "bundle"
        extract_source_snapshot_archive(archive_path, bundle_root)
        return load_bundle_details_from_directory(bundle_root)


def load_bundle_from_directory(repo_root: Path) -> AgentManifest:
    """Load and normalize one managed bundle checkout on disk."""
    return load_bundle_details_from_directory(repo_root).manifest


def load_bundle_details_from_directory(repo_root: Path) -> LoadedBundle:
    """Load one managed bundle checkout plus resolved prompt content."""
    manifest_path = repo_root / "dari.yml"
    try:
        raw_text = manifest_path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise ManifestValidationError(
            "Managed bundle is missing repo-root dari.yml."
        ) from exc

    data = _load_yaml_mapping(raw_text, manifest_path)
    issues: list[str] = []

    entrypoint_present = "entrypoint" in data
    _report_unknown_keys(data, TOP_LEVEL_FIELDS | {"entrypoint"}, issues, prefix="")
    if entrypoint_present:
        issues.append(
            "entrypoint: agent-level entrypoints are no longer supported; remove the root entrypoint and define per-tool handlers in tools/<name>/tool.yml"
        )

    name = _require_non_empty_string(data, "name", issues)
    harness = _require_harness(data, issues)
    instructions = _parse_instructions(data.get("instructions"), repo_root, issues)
    runtime = _parse_runtime(data.get("runtime"), repo_root, issues)
    sandbox = _parse_sandbox(data.get("sandbox"), issues)
    llm = _parse_llm(data.get("llm"), issues)
    env = _parse_env(data.get("env"), issues)
    secrets = _parse_secrets(data.get("secrets"), issues)
    _report_secret_env_overlap(secrets, env, issues)
    _report_llm_overlap(llm, secrets, env, issues)
    _report_sandbox_overlap(sandbox, secrets, issues)
    root_tools = _parse_root_tools(data.get("tools"), issues)
    discovered = _discover_tools(repo_root, issues)
    built_in_tools, custom_tools = _build_effective_tools(
        root_tools=root_tools,
        discovered_tools=discovered,
        issues=issues,
    )
    system_prompt = _load_instruction_text(
        instructions, repo_root=repo_root, issues=issues
    )

    if issues:
        raise ManifestValidationError(
            "Managed bundle validation failed:\n- " + "\n- ".join(issues)
        )

    assert instructions is not None
    assert runtime is not None
    assert system_prompt is not None
    return LoadedBundle(
        manifest=AgentManifest(
            name=name,
            harness=harness,
            instructions=instructions,
            runtime=runtime,
            sandbox=sandbox,
            llm=llm,
            built_in_tools=tuple(built_in_tools),
            custom_tools=tuple(custom_tools),
            secrets=tuple(secrets),
            env=env or {},
        ),
        system_prompt=system_prompt,
    )


def _load_yaml_mapping(raw_text: str, manifest_path: Path) -> dict[str, Any]:
    try:
        loaded = yaml.safe_load(raw_text)
    except yaml.YAMLError as exc:
        raise ManifestValidationError(
            f"Managed bundle manifest {manifest_path} contained invalid YAML: {exc}"
        ) from exc
    if loaded is None and yaml.compose(raw_text) is None:
        loaded = {}
    if not isinstance(loaded, dict):
        raise ManifestValidationError(
            "Managed bundle manifest must be a top-level mapping."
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


def _require_non_empty_string(
    mapping: Mapping[str, Any],
    field_name: str,
    issues: list[str],
) -> str:
    value = mapping.get(field_name)
    if value is None:
        issues.append(f"{field_name}: field is required")
        return ""
    return _coerce_non_empty_string(value, field_name, issues)


def _coerce_non_empty_string(
    value: object,
    field_name: str,
    issues: list[str],
) -> str:
    if not isinstance(value, str) or not value.strip():
        issues.append(f"{field_name}: expected a non-empty string")
        return ""
    return value.strip()


def _require_harness(
    data: Mapping[str, Any],
    issues: list[str],
) -> str:
    raw_harness = _require_non_empty_string(data, "harness", issues)
    if not raw_harness:
        return ""
    if raw_harness not in SUPPORTED_HARNESSES:
        issues.append(
            "harness: expected one of "
            + ", ".join(repr(value) for value in SUPPORTED_HARNESSES)
        )
        return ""
    return raw_harness


def _parse_instructions(
    value: object,
    repo_root: Path,
    issues: list[str],
) -> BundleInstructions | None:
    if value is None:
        issues.append("instructions: field is required")
        return None
    if not isinstance(value, Mapping):
        issues.append("instructions: expected a mapping")
        return None
    _report_unknown_keys(value, INSTRUCTIONS_FIELDS, issues, prefix="instructions")
    system_value = _coerce_non_empty_string(
        value.get("system"),
        "instructions.system",
        issues,
    )
    if not system_value:
        return None
    system_path = _validate_repo_file_reference(
        "instructions.system",
        system_value,
        repo_root,
        issues,
    )
    if system_path is None:
        return None
    return BundleInstructions(system=system_path)


def _parse_runtime(
    value: object,
    repo_root: Path,
    issues: list[str],
) -> ManifestRuntime | None:
    if value is None:
        issues.append("runtime: field is required")
        return None
    if not isinstance(value, Mapping):
        issues.append("runtime: expected a mapping")
        return None
    _report_unknown_keys(value, RUNTIME_FIELDS, issues, prefix="runtime")
    dockerfile = _coerce_non_empty_string(
        value.get("dockerfile"),
        "runtime.dockerfile",
        issues,
    )
    if not dockerfile:
        return None
    if dockerfile != "Dockerfile":
        issues.append("runtime.dockerfile: expected exactly 'Dockerfile'")
    if not (repo_root / "Dockerfile").is_file():
        issues.append("runtime.dockerfile: file does not exist at repo root")
        return None
    return ManifestRuntime(dockerfile="Dockerfile")


def _parse_llm(value: object, issues: list[str]) -> ManifestLlm | None:
    if value is None:
        return None
    if not isinstance(value, Mapping):
        issues.append("llm: expected a mapping")
        return None
    _report_unknown_keys(value, LLM_FIELDS, issues, prefix="llm")
    model = _coerce_non_empty_string(value.get("model"), "llm.model", issues)
    base_url = _coerce_non_empty_string(value.get("base_url"), "llm.base_url", issues)
    api_key_secret = _coerce_env_name(
        value.get("api_key_secret"),
        "llm.api_key_secret",
        issues,
    )
    if not (model and base_url and api_key_secret):
        return None
    return ManifestLlm(
        model=model,
        base_url=base_url,
        api_key_secret=api_key_secret,
    )


def _parse_sandbox(value: object, issues: list[str]) -> ManifestSandbox | None:
    if value is None:
        return None
    if not isinstance(value, Mapping):
        issues.append("sandbox: expected a mapping")
        return None
    _report_unknown_keys(value, SANDBOX_FIELDS, issues, prefix="sandbox")
    provider_raw = _coerce_non_empty_string(
        value.get("provider"), "sandbox.provider", issues
    )
    provider: ExecutionBackendProvider | None = None
    if provider_raw:
        try:
            provider = ExecutionBackendProvider(provider_raw)
        except ValueError:
            issues.append(
                "sandbox.provider: expected one of "
                + ", ".join(repr(item.value) for item in ExecutionBackendProvider)
            )
    if provider is not None and provider is not ExecutionBackendProvider.E2B:
        issues.append(
            f"sandbox.provider: provider {provider.value!r} is not supported yet"
        )
    provider_api_key_secret = _coerce_env_name(
        value.get("provider_api_key_secret"),
        "sandbox.provider_api_key_secret",
        issues,
    )
    if issues and (
        provider is None
        or provider is not ExecutionBackendProvider.E2B
        or not provider_api_key_secret
    ):
        return None
    assert provider is ExecutionBackendProvider.E2B
    return ManifestSandbox(
        provider=provider,
        provider_api_key_secret=provider_api_key_secret,
    )


def _load_instruction_text(
    instructions: BundleInstructions | None,
    *,
    repo_root: Path,
    issues: list[str],
) -> str | None:
    if instructions is None:
        return None

    prompt_path = repo_root / instructions.system
    try:
        return prompt_path.read_text(encoding="utf-8")
    except FileNotFoundError:
        issues.append("instructions.system: file does not exist")
        return None
    except UnicodeDecodeError:
        issues.append("instructions.system: file must be valid UTF-8 text")
        return None


def _parse_root_tools(value: object, issues: list[str]) -> tuple[RootToolOverride, ...]:
    if value is None:
        return ()
    if not isinstance(value, list):
        issues.append("tools: expected a list")
        return ()

    parsed: list[RootToolOverride] = []
    for index, item in enumerate(value):
        label = f"tools[{index}]"
        if not isinstance(item, Mapping):
            issues.append(f"{label}: expected an object")
            continue
        _report_unknown_keys(item, ROOT_TOOL_FIELDS, issues, prefix=label)
        name = _coerce_non_empty_string(item.get("name"), f"{label}.name", issues)
        kind = _coerce_non_empty_string(item.get("kind"), f"{label}.kind", issues)
        if kind and kind not in ROOT_TOOL_KINDS:
            issues.append(f"{label}.kind: expected one of 'main' or 'ephemeral'")
        raw_path = item.get("path")
        normalized_path: str | None = None
        if raw_path is not None:
            normalized_path = _normalize_relative_path(
                raw_path,
                label=f"{label}.path",
                issues=issues,
            )
            if normalized_path and not PurePosixPath(normalized_path).is_relative_to(
                PurePosixPath("tools")
            ):
                issues.append(f"{label}.path: expected a path under tools/")
        parsed.append(
            RootToolOverride(
                name=name,
                kind=(kind if kind in ROOT_TOOL_KINDS else "main"),  # type: ignore[arg-type]
                path=normalized_path,
            )
        )
    return tuple(parsed)


def _discover_tools(repo_root: Path, issues: list[str]) -> dict[str, DiscoveredTool]:
    tools_root = repo_root / "tools"
    if not tools_root.exists():
        return {}
    if not tools_root.is_dir():
        issues.append("tools: expected tools/ to be a directory")
        return {}

    discovered: dict[str, DiscoveredTool] = {}
    for child in sorted(tools_root.iterdir(), key=lambda path: path.name):
        label = (PurePosixPath("tools") / child.name).as_posix()
        if not child.is_dir():
            issues.append(f"{label}: every immediate tools/ entry must be a directory")
            continue
        tool = _load_tool_dir(tool_dir=child, repo_root=repo_root, issues=issues)
        if tool is not None:
            discovered[tool.source_path] = tool
    return discovered


def _load_tool_dir(
    *,
    tool_dir: Path,
    repo_root: Path,
    issues: list[str],
) -> DiscoveredTool | None:
    relative_dir = tool_dir.relative_to(repo_root).as_posix()
    tool_manifest_path = tool_dir / "tool.yml"
    if not tool_manifest_path.is_file():
        issues.append(f"{relative_dir}.tool.yml: tool.yml file is required")
        return None

    tool_data = _load_yaml_mapping(
        tool_manifest_path.read_text(encoding="utf-8"),
        tool_manifest_path,
    )
    _report_unknown_keys(tool_data, TOOL_FIELDS, issues, prefix=f"{relative_dir}.tool")
    source_name = _coerce_non_empty_string(
        tool_data.get("name"),
        f"{relative_dir}.tool.name",
        issues,
    )
    description = _coerce_non_empty_string(
        tool_data.get("description"),
        f"{relative_dir}.tool.description",
        issues,
    )
    runtime = _coerce_non_empty_string(
        tool_data.get("runtime"),
        f"{relative_dir}.tool.runtime",
        issues,
    )
    if runtime and runtime not in ("typescript", "python"):
        issues.append(
            f"{relative_dir}.tool.runtime: expected one of 'typescript', 'python'"
        )
    input_schema = _coerce_non_empty_string(
        tool_data.get("input_schema"),
        f"{relative_dir}.tool.input_schema",
        issues,
    )
    handler = _coerce_non_empty_string(
        tool_data.get("handler"),
        f"{relative_dir}.tool.handler",
        issues,
    )
    resolved_input_schema = _validate_tool_file_reference(
        field_name=f"{relative_dir}.tool.input_schema",
        raw_value=input_schema,
        tool_dir=tool_dir,
        repo_root=repo_root,
        issues=issues,
    )
    resolved_handler = _validate_handler_reference(
        field_name=f"{relative_dir}.tool.handler",
        raw_value=handler,
        tool_dir=tool_dir,
        repo_root=repo_root,
        issues=issues,
    )
    resolved_output_schema = None
    if tool_data.get("output_schema") is not None:
        output_schema = _coerce_non_empty_string(
            tool_data.get("output_schema"),
            f"{relative_dir}.tool.output_schema",
            issues,
        )
        if output_schema:
            resolved_output_schema = _validate_tool_file_reference(
                field_name=f"{relative_dir}.tool.output_schema",
                raw_value=output_schema,
                tool_dir=tool_dir,
                repo_root=repo_root,
                issues=issues,
            )
    retries = _optional_positive_int(
        f"{relative_dir}.tool.retries",
        tool_data.get("retries"),
        issues,
    )
    timeout_seconds = _optional_positive_int(
        f"{relative_dir}.tool.timeout_seconds",
        tool_data.get("timeout_seconds"),
        issues,
    )
    if not (
        source_name
        and description
        and runtime in ("typescript", "python")
        and resolved_input_schema
        and resolved_handler
    ):
        return None
    return DiscoveredTool(
        source_name=source_name,
        source_path=relative_dir,
        description=description,
        input_schema=resolved_input_schema,
        output_schema=resolved_output_schema,
        runtime=runtime,  # type: ignore[arg-type]
        handler=resolved_handler,
        retries=retries,
        timeout_seconds=timeout_seconds,
    )


def _build_effective_tools(
    *,
    root_tools: tuple[RootToolOverride, ...],
    discovered_tools: Mapping[str, DiscoveredTool],
    issues: list[str],
) -> tuple[list[BuiltInTool], list[CustomTool]]:
    built_in_tools: list[BuiltInTool] = []
    overrides_by_path: dict[str, RootToolOverride] = {}

    for index, entry in enumerate(root_tools):
        label = f"tools[{index}]"
        if entry.path is None:
            built_in_tools.append(
                BuiltInTool(name=entry.name, execution_mode=entry.kind)
            )
            continue
        if entry.path not in discovered_tools:
            issues.append(
                f"{label}.path: did not match a discovered tools/<name>/ directory"
            )
            continue
        if entry.path in overrides_by_path:
            issues.append(
                f"{label}.path: multiple root tool entries cannot target the same tool path"
            )
            continue
        overrides_by_path[entry.path] = entry

    custom_tools: list[CustomTool] = []
    for source_path, tool in sorted(discovered_tools.items()):
        override = overrides_by_path.get(source_path)
        custom_tools.append(
            CustomTool(
                name=tool.source_name if override is None else override.name,
                source_name=tool.source_name,
                source_path=tool.source_path,
                description=tool.description,
                input_schema=tool.input_schema,
                output_schema=tool.output_schema,
                runtime=tool.runtime,
                handler=tool.handler,
                retries=tool.retries,
                timeout_seconds=tool.timeout_seconds,
                execution_mode="client" if override is None else override.kind,
            )
        )

    _report_duplicate_tool_names(built_in_tools, custom_tools, issues)
    return built_in_tools, custom_tools


def _report_duplicate_tool_names(
    built_in_tools: list[BuiltInTool],
    custom_tools: list[CustomTool],
    issues: list[str],
) -> None:
    seen: set[str] = set()
    for tool in [*built_in_tools, *custom_tools]:
        if tool.name in seen:
            issues.append(f"tool name {tool.name!r}: duplicate tool name")
            continue
        seen.add(tool.name)


def _validate_repo_file_reference(
    field_name: str,
    raw_value: str,
    repo_root: Path,
    issues: list[str],
) -> str | None:
    normalized = _normalize_relative_path(raw_value, label=field_name, issues=issues)
    if normalized is None:
        return None
    if not (repo_root / normalized).is_file():
        issues.append(f"{field_name}: file does not exist")
        return None
    return normalized


def _validate_tool_file_reference(
    *,
    field_name: str,
    raw_value: str,
    tool_dir: Path,
    repo_root: Path,
    issues: list[str],
) -> str | None:
    normalized = _normalize_relative_path(raw_value, label=field_name, issues=issues)
    if normalized is None:
        return None
    target_path = tool_dir / normalized
    if not target_path.is_file():
        issues.append(f"{field_name}: file does not exist")
        return None
    return target_path.relative_to(repo_root).as_posix()


def _validate_handler_reference(
    *,
    field_name: str,
    raw_value: str,
    tool_dir: Path,
    repo_root: Path,
    issues: list[str],
) -> str | None:
    module_path, separator, export_name = raw_value.partition(":")
    if (
        separator != ":"
        or not module_path.strip()
        or not export_name.strip()
        or ":" in export_name
    ):
        issues.append(f"{field_name}: expected a '<module-or-path>:<export>' reference")
        return None
    normalized = _normalize_relative_path(module_path, label=field_name, issues=issues)
    if normalized is None:
        return None
    target_path = tool_dir / normalized
    if not target_path.is_file():
        issues.append(f"{field_name}: handler target file does not exist")
        return None
    return f"{target_path.relative_to(repo_root).as_posix()}:{export_name.strip()}"


def _normalize_relative_path(
    value: object,
    *,
    label: str,
    issues: list[str],
) -> str | None:
    if not isinstance(value, str) or not value.strip():
        issues.append(f"{label}: expected a non-empty relative path")
        return None
    candidate = PurePosixPath(value.strip())
    if candidate.is_absolute():
        issues.append(f"{label}: expected a relative path")
        return None
    if not candidate.parts or any(part in {"", ".", ".."} for part in candidate.parts):
        issues.append(f"{label}: path must not contain '.', '..', or empty segments")
        return None
    return candidate.as_posix()


def _optional_positive_int(
    field_name: str, value: object, issues: list[str]
) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        issues.append(f"{field_name}: expected a positive integer")
        return None
    return value


def _parse_env(value: Any, issues: list[str]) -> dict[str, str] | None:
    if value is None:
        return None
    if not isinstance(value, dict):
        issues.append("env: expected a mapping")
        return None

    env: dict[str, str] = {}
    for raw_name, raw_value in value.items():
        if not isinstance(raw_name, str):
            issues.append("env: expected string keys")
            continue
        name = raw_name.strip()
        if not ENVIRONMENT_VARIABLE_NAME_PATTERN.fullmatch(name):
            issues.append(
                f"env.{raw_name}: expected a name matching ^[A-Z_][A-Z0-9_]*$"
            )
            continue
        if not isinstance(raw_value, str):
            issues.append(f"env.{raw_name}: expected a string value")
            continue
        env[name] = raw_value
    return env


def _parse_secrets(value: Any, issues: list[str]) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        issues.append(
            "secrets: expected a list of secret names; secret values must not live in the manifest"
        )
        return []

    secrets: list[str] = []
    seen: set[str] = set()
    for index, item in enumerate(value):
        if not isinstance(item, str) or not ENVIRONMENT_VARIABLE_NAME_PATTERN.fullmatch(
            item.strip()
        ):
            issues.append(
                f"secrets[{index}]: expected a secret name matching ^[A-Z_][A-Z0-9_]*$"
            )
            continue
        name = item.strip()
        if name in seen:
            issues.append(f"secrets[{index}]: duplicate secret name {name!r}")
            continue
        seen.add(name)
        secrets.append(name)
    return secrets


def _report_llm_overlap(
    llm: ManifestLlm | None,
    secrets: list[str],
    env: Mapping[str, str] | None,
    issues: list[str],
) -> None:
    if llm is None:
        return
    if llm.api_key_secret in secrets:
        issues.append("llm.api_key_secret: must not also appear in secrets")
    if OPENAI_API_KEY_ENV_NAME in secrets:
        issues.append("secrets: must not include OPENAI_API_KEY when llm is configured")
    if env and OPENAI_API_KEY_ENV_NAME in env:
        issues.append("env.OPENAI_API_KEY: must not be set when llm is configured")


def _report_sandbox_overlap(
    sandbox: ManifestSandbox | None,
    secrets: list[str],
    issues: list[str],
) -> None:
    if sandbox is None:
        return
    if sandbox.provider_api_key_secret in secrets:
        issues.append(
            "sandbox.provider_api_key_secret: must not also appear in secrets"
        )


def _report_secret_env_overlap(
    secrets: list[str],
    env: Mapping[str, str] | None,
    issues: list[str],
) -> None:
    if not env:
        return
    overlap = sorted(set(secrets) & set(env))
    if overlap:
        issues.append(
            "secrets: secret names must not overlap env keys: " + ", ".join(overlap)
        )


def _coerce_env_name(value: object, field_name: str, issues: list[str]) -> str:
    if not isinstance(value, str) or not value.strip():
        issues.append(f"{field_name}: expected a non-empty string")
        return ""
    normalized = value.strip()
    if not ENVIRONMENT_VARIABLE_NAME_PATTERN.fullmatch(normalized):
        issues.append(
            f"{field_name}: expected a secret name matching ^[A-Z_][A-Z0-9_]*$"
        )
        return ""
    return normalized
