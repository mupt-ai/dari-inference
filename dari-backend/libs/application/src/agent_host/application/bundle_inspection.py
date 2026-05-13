"""Managed bundle inspection for uploaded source snapshots."""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path, PurePosixPath
import re
from tempfile import TemporaryDirectory
from typing import Any, Literal, Mapping

import yaml

from agent_host.contracts import (
    AgentManifest,
    BundleSkill,
    BundleExtension,
    BundleInstructions,
    BuiltInTool,
    CustomTool,
    ManifestLlm,
    ManifestRetryPolicy,
    ManifestSandbox,
    ManifestSandboxPackages,
    ManifestSandboxResources,
    ManifestSandboxRuntimes,
    ManifestSandboxSetup,
)
from agent_host.contracts.json_schema_validation import check_json_schema
from agent_host.contracts.payload_helpers import (
    coerce_non_empty_string,
    coerce_optional_environment_variable_name_field,
    coerce_optional_non_empty_string,
    optional_bool_field,
    optional_positive_int_field,
    require_non_empty_string_field,
)
from agent_host.domain import ExecutionBackendProvider, normalize_storage_binding_name
from agent_host.execution import extract_source_snapshot_archive
from agent_host.execution.runtime.managed import (
    DEFAULT_MANAGED_BUILTIN_TOOLS,
    SUPPORTED_MANAGED_BUILTIN_TOOLS,
)

from .errors import ManifestValidationError

SUPPORTED_HARNESSES = ("pi",)
TOP_LEVEL_FIELDS = {
    "name",
    "harness",
    "instructions",
    "sandbox",
    "llm",
    "built_in_tools",
    "custom_tools",
    "skills",
    "extensions",
}
INSTRUCTIONS_FIELDS = {"system"}
SANDBOX_FIELDS = {
    "provider",
    "provider_api_key_secret",
    "dockerfile",
    "env",
    "secrets",
    "resources",
    "runtimes",
    "packages",
    "setup",
    "internet_access",
    "storage_mount_path",
    "storage_binding",
}
SANDBOX_RESOURCES_FIELDS = {"cpu", "memory_mb"}
SANDBOX_RUNTIMES_FIELDS = {"node", "python", "go"}
SANDBOX_PACKAGES_FIELDS = {"apt"}
SANDBOX_SETUP_FIELDS = {"script"}
LLM_FIELDS = {"model", "base_url", "api_key_secret", "retry_policy"}
ROOT_TOOL_FIELDS = {
    "name",
    "path",
    "kind",
    "runtime",
    "handler",
    "description",
    "retries",
    "retry_policy",
    "timeout_seconds",
}
ROOT_SKILL_FIELDS = {"name", "path"}
ROOT_EXTENSION_FIELDS = {"name", "path"}
CODE_FIRST_TOOL_METADATA_PATH = Path(".dari/code-first-tools.json")
# Deprecated: legacy explicit tools/<name>/tool.yml manifests.
DEPRECATED_TOOL_MANIFEST_FIELDS = {
    "name",
    "description",
    "input_schema",
    "output_schema",
    "runtime",
    "handler",
    "retries",
    "retry_policy",
    "timeout_seconds",
}
ROOT_TOOL_KINDS = ("main", "external")
SKILL_FRONTMATTER_FIELDS = {
    "name",
    "description",
    "disable-model-invocation",
}
SKILL_NAME_PATTERN = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
SKILL_NAME_MAX_LENGTH = 64
SKILL_DESCRIPTION_MAX_LENGTH = 1024


@dataclass(frozen=True)
class RootToolOverride:
    """One root tool entry before normalization."""

    name: str
    kind: Literal["main", "external"]
    path: str | None = None
    runtime: Literal["typescript", "python"] | None = None
    handler: str | None = None
    description: str | None = None
    retries: int | None = None
    retry_policy: ManifestRetryPolicy | None = None
    timeout_seconds: int | None = None


@dataclass(frozen=True)
class DiscoveredTool:
    """One discovered custom tool from the uploaded bundle."""

    source_name: str
    source_path: str
    description: str
    input_schema: str | None
    runtime: Literal["typescript", "python"] | None
    handler: str | None
    output_schema: str | None = None
    input_schema_json: dict[str, Any] | None = None
    output_schema_json: dict[str, Any] | None = None
    retries: int | None = None
    retry_policy: ManifestRetryPolicy | None = None
    timeout_seconds: int | None = None


@dataclass(frozen=True)
class CodeFirstToolMetadata:
    """CLI-generated schema metadata for a code-first tool."""

    input_schema_json: dict[str, Any]
    output_schema_json: dict[str, Any] | None = None


@dataclass(frozen=True)
class LoadedBundle:
    """Normalized bundle data plus resolved instruction content."""

    manifest: AgentManifest
    system_prompt: str
    agents_md: str | None = None


@dataclass(frozen=True)
class RootSkillOverride:
    """One declared skill path before normalization."""

    name: str
    path: str


@dataclass(frozen=True)
class RootExtensionOverride:
    """One declared extension path before normalization."""

    name: str
    path: str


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
            "entrypoint: agent-level entrypoints are no longer supported; remove the root entrypoint and define per-tool handlers in custom_tools entries"
        )

    name = require_non_empty_string_field(data, "name", issues)
    harness = _require_harness(data, issues)
    instructions = _parse_instructions(data.get("instructions"), repo_root, issues)
    sandbox = _parse_sandbox(data.get("sandbox"), repo_root, issues)
    llm = _parse_llm(data.get("llm"), issues)
    root_built_in_tools = _parse_root_built_in_tools(
        data.get("built_in_tools"),
        declared="built_in_tools" in data,
        issues=issues,
    )
    root_tools = _parse_root_tools(data.get("custom_tools"), issues)
    root_skills = _parse_root_skills(data.get("skills"), issues)
    root_extensions = _parse_root_extensions(data.get("extensions"), issues)
    discovered = _discover_tools(
        repo_root,
        issues,
        referenced_tools={
            tool.path: tool for tool in root_tools if tool.path is not None
        },
    )
    built_in_tools, custom_tools = _build_effective_tools(
        root_built_in_tools=root_built_in_tools,
        root_tools=root_tools,
        discovered_tools=discovered,
        issues=issues,
    )
    skills = _build_effective_skills(
        root_skills=root_skills,
        repo_root=repo_root,
        issues=issues,
    )
    extensions = _build_effective_extensions(
        root_extensions=root_extensions,
        repo_root=repo_root,
        extensions_declared="extensions" in data,
        issues=issues,
    )
    system_prompt = _load_instruction_text(
        instructions, repo_root=repo_root, issues=issues
    )
    agents_md = _load_agents_md(repo_root=repo_root, issues=issues)

    if issues:
        raise ManifestValidationError(
            "Managed bundle validation failed:\n- " + "\n- ".join(issues)
        )

    assert instructions is not None
    assert system_prompt is not None
    return LoadedBundle(
        manifest=AgentManifest(
            name=name,
            harness=harness,
            instructions=instructions,
            sandbox=sandbox,
            llm=llm,
            built_in_tools=tuple(built_in_tools),
            custom_tools=tuple(custom_tools),
            skills=tuple(skills),
            extensions=tuple(extensions),
        ),
        system_prompt=system_prompt,
        agents_md=agents_md,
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


def _require_harness(
    data: Mapping[str, Any],
    issues: list[str],
) -> str:
    raw_harness = require_non_empty_string_field(data, "harness", issues)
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
    value: Any,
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
    system_value = coerce_non_empty_string(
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


def _parse_llm(value: Any, issues: list[str]) -> ManifestLlm | None:
    if value is None:
        issues.append("llm: field is required")
        return None
    if not isinstance(value, Mapping):
        issues.append("llm: expected a mapping")
        return None
    _report_unknown_keys(value, LLM_FIELDS, issues, prefix="llm")
    model = coerce_non_empty_string(value.get("model"), "llm.model", issues)
    base_url = coerce_optional_non_empty_string(
        value.get("base_url"), "llm.base_url", issues
    )
    api_key_secret = coerce_optional_environment_variable_name_field(
        value.get("api_key_secret"),
        "llm.api_key_secret",
        issues,
        expected_label="secret name",
    )
    retry_policy = _parse_retry_policy(
        value.get("retry_policy"),
        label="llm.retry_policy",
        issues=issues,
        default_when_missing=True,
    )
    if base_url and not api_key_secret:
        issues.append("llm.api_key_secret: required when llm.base_url is set")
    if not model or (base_url and not api_key_secret) or retry_policy is None:
        return None
    return ManifestLlm(
        model=model,
        base_url=base_url,
        api_key_secret=api_key_secret,
        retry_policy=retry_policy,
    )


def _parse_retry_policy(
    value: Any,
    *,
    label: str,
    issues: list[str],
    default_when_missing: bool = False,
) -> ManifestRetryPolicy | None:
    if value is None and not default_when_missing:
        return None
    try:
        return ManifestRetryPolicy.from_object(value, label=label)
    except ValueError as exc:
        issues.append(str(exc).removeprefix("Manifest "))
        return None


def _parse_tool_retry_config(
    tool_data: Mapping[str, Any],
    *,
    execution_kind: Literal["main", "external"],
    relative_dir: str,
    override_retries: int | None,
    override_retry_policy: ManifestRetryPolicy | None,
    issues: list[str],
) -> tuple[int | None, ManifestRetryPolicy | None]:
    raw_retries = tool_data.get("retries")
    raw_retry_policy = tool_data.get("retry_policy")
    if execution_kind != "main":
        if raw_retries is not None:
            issues.append(
                f"{relative_dir}.tool.retries: external tools must not set retries"
            )
        if raw_retry_policy is not None:
            issues.append(
                f"{relative_dir}.tool.retry_policy: external tools must not set retry_policy"
            )
        return None, None

    if raw_retries is not None and raw_retry_policy is not None:
        issues.append(
            f"{relative_dir}.tool: must not set both retries and retry_policy"
        )
    legacy_retries = optional_positive_int_field(
        f"{relative_dir}.tool.retries",
        raw_retries,
        issues,
    )
    legacy_retry_policy = _parse_retry_policy(
        raw_retry_policy,
        label=f"{relative_dir}.tool.retry_policy",
        issues=issues,
    )

    if override_retries is not None:
        if legacy_retries is not None and legacy_retries != override_retries:
            issues.append(
                f"{relative_dir}.tool.retries: does not match root tool retries {override_retries!r}"
            )
        if legacy_retry_policy is not None:
            issues.append(
                f"{relative_dir}.tool.retry_policy: cannot be combined with root tool retries"
            )
        return override_retries, None
    if override_retry_policy is not None:
        if legacy_retries is not None:
            issues.append(
                f"{relative_dir}.tool.retries: cannot be combined with root tool retry_policy"
            )
        if (
            legacy_retry_policy is not None
            and legacy_retry_policy != override_retry_policy
        ):
            issues.append(
                f"{relative_dir}.tool.retry_policy: does not match root tool retry_policy"
            )
        return None, override_retry_policy
    return legacy_retries, legacy_retry_policy


def _parse_sandbox(
    value: Any,
    repo_root: Path,
    issues: list[str],
) -> ManifestSandbox | None:
    if value is None:
        return None
    if not isinstance(value, Mapping):
        issues.append("sandbox: expected a mapping")
        return None
    _report_unknown_keys(value, SANDBOX_FIELDS, issues, prefix="sandbox")
    provider_raw = coerce_optional_non_empty_string(
        value.get("provider"), "sandbox.provider", issues
    )
    provider: ExecutionBackendProvider | None = (
        ExecutionBackendProvider.E2B if provider_raw is None else None
    )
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
    provider_api_key_secret = coerce_optional_environment_variable_name_field(
        value.get("provider_api_key_secret"),
        "sandbox.provider_api_key_secret",
        issues,
        expected_label="secret name",
    )
    dockerfile = _parse_sandbox_dockerfile(value.get("dockerfile"), repo_root, issues)
    env = _parse_sandbox_env(value.get("env"), issues)
    secrets = _parse_sandbox_secrets(value.get("secrets"), issues)
    resources = _parse_sandbox_resources(value.get("resources"), issues)
    runtimes = _parse_sandbox_runtimes(value.get("runtimes"), issues)
    packages = _parse_sandbox_packages(value.get("packages"), issues)
    setup = _parse_sandbox_setup(value.get("setup"), repo_root, issues)
    internet_access = optional_bool_field(
        value.get("internet_access"),
        field_name="sandbox.internet_access",
        issues=issues,
    )
    storage_mount_path = coerce_optional_non_empty_string(
        value.get("storage_mount_path"), "sandbox.storage_mount_path", issues
    )
    if storage_mount_path is not None and storage_mount_path != "/workspace":
        issues.append("sandbox.storage_mount_path: expected '/workspace'")
        storage_mount_path = None
    storage_binding = coerce_optional_non_empty_string(
        value.get("storage_binding"), "sandbox.storage_binding", issues
    )
    if storage_binding is not None:
        try:
            storage_binding = normalize_storage_binding_name(
                storage_binding, label="sandbox.storage_binding"
            )
        except ValueError as exc:
            issues.append(str(exc))
            storage_binding = None
    if dockerfile and (
        runtimes is not None or packages is not None or setup is not None
    ):
        issues.append(
            "sandbox.dockerfile: cannot be combined with sandbox.runtimes, sandbox.packages, or sandbox.setup"
        )
    if provider is None or provider is not ExecutionBackendProvider.E2B:
        return None
    return ManifestSandbox(
        provider=provider,
        provider_api_key_secret=provider_api_key_secret,
        dockerfile=dockerfile,
        env=env,
        secrets=tuple(secrets),
        resources=resources,
        runtimes=runtimes,
        packages=packages,
        setup=setup,
        internet_access=False if internet_access is None else internet_access,
        storage_mount_path=storage_mount_path,  # type: ignore[arg-type]
        storage_binding=storage_binding,
    )


def _parse_sandbox_dockerfile(
    value: Any,
    repo_root: Path,
    issues: list[str],
) -> str | None:
    if value is None:
        return None
    raw = coerce_non_empty_string(value, "sandbox.dockerfile", issues)
    if not raw:
        return None
    dockerfile_path = _normalize_relative_path(
        raw, label="sandbox.dockerfile", issues=issues
    )
    if dockerfile_path is None:
        return None
    if not (repo_root / dockerfile_path).is_file():
        issues.append(
            f"sandbox.dockerfile: file {dockerfile_path!r} does not exist in the bundle"
        )
        return None
    return dockerfile_path


def _parse_sandbox_resources(
    value: Any,
    issues: list[str],
) -> ManifestSandboxResources | None:
    if value is None:
        return None
    if not isinstance(value, Mapping):
        issues.append("sandbox.resources: expected a mapping")
        return None
    _report_unknown_keys(
        value, SANDBOX_RESOURCES_FIELDS, issues, prefix="sandbox.resources"
    )
    cpu = optional_positive_int_field("sandbox.resources.cpu", value.get("cpu"), issues)
    memory_mb = optional_positive_int_field(
        "sandbox.resources.memory_mb", value.get("memory_mb"), issues
    )
    if cpu is None and memory_mb is None:
        return None
    return ManifestSandboxResources(cpu=cpu, memory_mb=memory_mb)


def _parse_sandbox_runtimes(
    value: Any,
    issues: list[str],
) -> ManifestSandboxRuntimes | None:
    if value is None:
        return None
    if not isinstance(value, Mapping):
        issues.append("sandbox.runtimes: expected a mapping")
        return None
    _report_unknown_keys(
        value, SANDBOX_RUNTIMES_FIELDS, issues, prefix="sandbox.runtimes"
    )
    node = coerce_optional_non_empty_string(
        value.get("node"), "sandbox.runtimes.node", issues
    )
    python = coerce_optional_non_empty_string(
        value.get("python"), "sandbox.runtimes.python", issues
    )
    go = coerce_optional_non_empty_string(
        value.get("go"), "sandbox.runtimes.go", issues
    )
    if node is None and python is None and go is None:
        return None
    return ManifestSandboxRuntimes(node=node, python=python, go=go)


def _parse_sandbox_packages(
    value: Any,
    issues: list[str],
) -> ManifestSandboxPackages | None:
    if value is None:
        return None
    if not isinstance(value, Mapping):
        issues.append("sandbox.packages: expected a mapping")
        return None
    _report_unknown_keys(
        value, SANDBOX_PACKAGES_FIELDS, issues, prefix="sandbox.packages"
    )
    apt = _parse_string_list(value.get("apt"), "sandbox.packages.apt", issues)
    if not apt:
        return None
    return ManifestSandboxPackages(apt=tuple(apt))


def _parse_sandbox_setup(
    value: Any,
    repo_root: Path,
    issues: list[str],
) -> ManifestSandboxSetup | None:
    if value is None:
        return None
    if not isinstance(value, Mapping):
        issues.append("sandbox.setup: expected a mapping")
        return None
    _report_unknown_keys(value, SANDBOX_SETUP_FIELDS, issues, prefix="sandbox.setup")
    script = _normalize_relative_path(
        value.get("script"), label="sandbox.setup.script", issues=issues
    )
    if script is None:
        return None
    if not (repo_root / script).is_file():
        issues.append(
            f"sandbox.setup.script: file {script!r} does not exist in the bundle"
        )
        return None
    return ManifestSandboxSetup(script=script)


def _parse_string_list(value: Any, label: str, issues: list[str]) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        issues.append(f"{label}: expected a list")
        return []
    parsed: list[str] = []
    for index, item in enumerate(value):
        text = coerce_non_empty_string(item, f"{label}[{index}]", issues)
        if text:
            parsed.append(text)
    return parsed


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


def _load_agents_md(*, repo_root: Path, issues: list[str]) -> str | None:
    agents_path = repo_root / "AGENTS.md"
    if not agents_path.exists():
        return None
    try:
        return agents_path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        issues.append("AGENTS.md: file must be valid UTF-8 text")
        return None


def _parse_root_built_in_tools(
    value: Any,
    *,
    declared: bool,
    issues: list[str],
) -> tuple[BuiltInTool, ...]:
    if not declared:
        return tuple(
            BuiltInTool(name=name, execution_mode="main")
            for name in DEFAULT_MANAGED_BUILTIN_TOOLS
        )
    if not isinstance(value, list):
        issues.append("built_in_tools: expected a list")
        return ()

    parsed: list[BuiltInTool] = []
    seen: set[str] = set()
    for index, item in enumerate(value):
        label = f"built_in_tools[{index}]"
        name = coerce_non_empty_string(item, label, issues)
        if not name:
            continue
        if name not in SUPPORTED_MANAGED_BUILTIN_TOOLS:
            supported = ", ".join(sorted(SUPPORTED_MANAGED_BUILTIN_TOOLS))
            issues.append(f"{label}: expected one of {supported}")
            continue
        if name in seen:
            continue
        seen.add(name)
        parsed.append(BuiltInTool(name=name, execution_mode="main"))
    return tuple(parsed)


def _parse_root_tools(value: Any, issues: list[str]) -> tuple[RootToolOverride, ...]:
    if value is None:
        return ()
    if not isinstance(value, list):
        issues.append("custom_tools: expected a list")
        return ()

    parsed: list[RootToolOverride] = []
    for index, item in enumerate(value):
        label = f"custom_tools[{index}]"
        if not isinstance(item, Mapping):
            issues.append(f"{label}: expected an object")
            continue
        _report_unknown_keys(item, ROOT_TOOL_FIELDS, issues, prefix=label)
        name = coerce_non_empty_string(item.get("name"), f"{label}.name", issues)
        raw_path = item.get("path")
        normalized_path: str | None = None
        if raw_path is None:
            issues.append(
                f"{label}.path: expected a path under tools/; declare built-ins in built_in_tools"
            )
        else:
            normalized_path = _normalize_relative_path(
                raw_path,
                label=f"{label}.path",
                issues=issues,
            )
            if normalized_path and not PurePosixPath(normalized_path).is_relative_to(
                PurePosixPath("tools")
            ):
                issues.append(f"{label}.path: expected a path under tools/")
        kind = coerce_non_empty_string(item.get("kind"), f"{label}.kind", issues)
        if kind and kind not in ROOT_TOOL_KINDS:
            issues.append(f"{label}.kind: expected one of 'main', 'external'")
        runtime = coerce_optional_non_empty_string(
            item.get("runtime"), f"{label}.runtime", issues
        )
        if runtime and runtime not in ("typescript", "python"):
            issues.append(f"{label}.runtime: expected one of 'typescript', 'python'")
        handler = coerce_optional_non_empty_string(
            item.get("handler"), f"{label}.handler", issues
        )
        description = coerce_optional_non_empty_string(
            item.get("description"), f"{label}.description", issues
        )
        raw_retries = item.get("retries")
        raw_retry_policy = item.get("retry_policy")
        if raw_retries is not None and raw_retry_policy is not None:
            issues.append(f"{label}: must not set both retries and retry_policy")
        retries = optional_positive_int_field(f"{label}.retries", raw_retries, issues)
        retry_policy = _parse_retry_policy(
            raw_retry_policy,
            label=f"{label}.retry_policy",
            issues=issues,
        )
        timeout_seconds = optional_positive_int_field(
            f"{label}.timeout_seconds", item.get("timeout_seconds"), issues
        )
        if kind == "external":
            if runtime is not None:
                issues.append(f"{label}.runtime: external tools must not set runtime")
            if handler is not None:
                issues.append(f"{label}.handler: external tools must not set handler")
            if retries is not None:
                issues.append(f"{label}.retries: external tools must not set retries")
            if retry_policy is not None:
                issues.append(
                    f"{label}.retry_policy: external tools must not set retry_policy"
                )
        parsed.append(
            RootToolOverride(
                name=name,
                kind=(kind if kind in ROOT_TOOL_KINDS else "main"),  # type: ignore[arg-type]
                path=normalized_path,
                runtime=(runtime if runtime in ("typescript", "python") else None),  # type: ignore[arg-type]
                handler=handler,
                description=description,
                retries=retries,
                retry_policy=retry_policy,
                timeout_seconds=timeout_seconds,
            )
        )
    return tuple(parsed)


def _parse_inline_json_schema(
    value: Any,
    *,
    field_name: str,
    issues: list[str],
) -> dict[str, Any] | None:
    if value is None:
        return None
    if not isinstance(value, dict):
        issues.append(f"{field_name}: expected a JSON Schema object")
        return None
    validation_error = check_json_schema(value, label=field_name)
    if validation_error is not None:
        issues.append(validation_error)
        return None
    return value


def _parse_root_skills(
    value: Any,
    issues: list[str],
) -> tuple[RootSkillOverride, ...]:
    if value is None:
        return ()
    if not isinstance(value, list):
        issues.append("skills: expected a list")
        return ()

    parsed: list[RootSkillOverride] = []
    seen_names: set[str] = set()
    seen_paths: set[str] = set()
    for index, item in enumerate(value):
        label = f"skills[{index}]"
        if not isinstance(item, Mapping):
            issues.append(f"{label}: expected an object")
            continue
        _report_unknown_keys(item, ROOT_SKILL_FIELDS, issues, prefix=label)
        name = coerce_non_empty_string(item.get("name"), f"{label}.name", issues)
        path = _normalize_relative_path(
            item.get("path"),
            label=f"{label}.path",
            issues=issues,
        )
        if path and not PurePosixPath(path).is_relative_to(PurePosixPath("skills")):
            issues.append(f"{label}.path: expected a path under skills/")
            continue
        if not name or path is None:
            continue
        if name in seen_names:
            issues.append(f"{label}.name: duplicate declared skill name {name!r}")
            continue
        if path in seen_paths:
            issues.append(f"{label}.path: duplicate declared skill path {path!r}")
            continue
        seen_names.add(name)
        seen_paths.add(path)
        parsed.append(RootSkillOverride(name=name, path=path))
    return tuple(parsed)


def _parse_root_extensions(
    value: Any,
    issues: list[str],
) -> tuple[RootExtensionOverride, ...]:
    if value is None:
        return ()
    if not isinstance(value, list):
        issues.append("extensions: expected a list")
        return ()

    parsed: list[RootExtensionOverride] = []
    seen_names: set[str] = set()
    seen_paths: set[str] = set()
    for index, item in enumerate(value):
        label = f"extensions[{index}]"
        if not isinstance(item, Mapping):
            issues.append(f"{label}: expected an object")
            continue
        _report_unknown_keys(item, ROOT_EXTENSION_FIELDS, issues, prefix=label)
        name = coerce_non_empty_string(item.get("name"), f"{label}.name", issues)
        path = _normalize_relative_path(
            item.get("path"),
            label=f"{label}.path",
            issues=issues,
        )
        if path and not PurePosixPath(path).is_relative_to(PurePosixPath("extensions")):
            issues.append(f"{label}.path: expected a path under extensions/")
            continue
        if not name or path is None:
            continue
        expected_path = (PurePosixPath("extensions") / name).as_posix()
        if path != expected_path:
            issues.append(f"{label}.path: expected extensions/{name}")
            continue
        if name in seen_names:
            issues.append(f"{label}.name: duplicate declared extension name {name!r}")
            continue
        if path in seen_paths:
            issues.append(f"{label}.path: duplicate declared extension path {path!r}")
            continue
        seen_names.add(name)
        seen_paths.add(path)
        parsed.append(RootExtensionOverride(name=name, path=path))
    return tuple(parsed)


def _parse_code_first_tool_metadata(
    repo_root: Path,
    issues: list[str],
) -> dict[str, CodeFirstToolMetadata]:
    metadata_path = repo_root / CODE_FIRST_TOOL_METADATA_PATH
    if not metadata_path.exists():
        return {}
    try:
        data = json.loads(metadata_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        issues.append(f"{CODE_FIRST_TOOL_METADATA_PATH}: invalid JSON: {exc.msg}")
        return {}
    if not isinstance(data, Mapping):
        issues.append(f"{CODE_FIRST_TOOL_METADATA_PATH}: expected an object")
        return {}
    if data.get("version") != 1:
        issues.append(f"{CODE_FIRST_TOOL_METADATA_PATH}.version: expected 1")
        return {}
    raw_tools = data.get("tools")
    if not isinstance(raw_tools, list):
        issues.append(f"{CODE_FIRST_TOOL_METADATA_PATH}.tools: expected a list")
        return {}

    parsed: dict[str, CodeFirstToolMetadata] = {}
    for index, item in enumerate(raw_tools):
        label = f"{CODE_FIRST_TOOL_METADATA_PATH}.tools[{index}]"
        if not isinstance(item, Mapping):
            issues.append(f"{label}: expected an object")
            continue
        relative_path = _normalize_relative_path(
            item.get("path"),
            label=f"{label}.path",
            issues=issues,
        )
        if relative_path is None:
            continue
        metadata_tool_path = PurePosixPath(relative_path)
        if not metadata_tool_path.is_relative_to(PurePosixPath("tools")):
            issues.append(f"{label}.path: expected a path under tools/")
            continue
        if metadata_tool_path.suffix:
            issues.append(f"{label}.path: expected a tool directory under tools/")
            continue
        if item.get("input_schema_json") is None:
            issues.append(f"{label}.input_schema_json: expected a JSON Schema object")
            continue
        input_schema_json = _parse_inline_json_schema(
            item.get("input_schema_json"),
            field_name=f"{label}.input_schema_json",
            issues=issues,
        )
        output_schema_json = _parse_inline_json_schema(
            item.get("output_schema_json"),
            field_name=f"{label}.output_schema_json",
            issues=issues,
        )
        if input_schema_json is None:
            continue
        if relative_path in parsed:
            issues.append(
                f"{label}.path: duplicate code-first tool path {relative_path!r}"
            )
            continue
        parsed[relative_path] = CodeFirstToolMetadata(
            input_schema_json=input_schema_json,
            output_schema_json=output_schema_json,
        )
    return parsed


def _discover_tools(
    repo_root: Path,
    issues: list[str],
    *,
    referenced_tools: Mapping[str, RootToolOverride],
) -> dict[str, DiscoveredTool]:
    if not referenced_tools:
        return {}
    tools_root = repo_root / "tools"
    if not tools_root.is_dir():
        issues.append("custom_tools: expected tools/ to be a directory")
        return {}

    code_first_tools = _parse_code_first_tool_metadata(repo_root, issues)
    discovered: dict[str, DiscoveredTool] = {}
    for relative_path, override in sorted(referenced_tools.items()):
        code_first_metadata = code_first_tools.get(relative_path)
        if code_first_metadata is not None:
            tool = _load_code_first_tool(
                repo_root=repo_root,
                relative_path=relative_path,
                override=override,
                metadata=code_first_metadata,
                issues=issues,
            )
        else:
            tool_dir = repo_root / relative_path
            if not tool_dir.exists():
                issues.append(
                    f"{relative_path}: referenced tool directory does not exist"
                )
                continue
            if not tool_dir.is_dir():
                issues.append(
                    f"{relative_path}: referenced tool path must be a directory"
                )
                continue
            tool = _load_tool_dir(
                tool_dir=tool_dir,
                repo_root=repo_root,
                override=override,
                issues=issues,
            )
        if tool is not None:
            discovered[tool.source_path] = tool
    return discovered


def _load_code_first_tool(
    *,
    repo_root: Path,
    relative_path: str,
    override: RootToolOverride,
    metadata: CodeFirstToolMetadata,
    issues: list[str],
) -> DiscoveredTool | None:
    target_path = repo_root / relative_path
    if not target_path.exists():
        issues.append(
            f"{relative_path}: referenced code-first tool path does not exist"
        )
        return None
    if not target_path.is_dir():
        issues.append(
            f"{relative_path}: referenced code-first tool path must be a directory"
        )
        return None
    if override.description is None:
        issues.append(f"{relative_path}: code-first tools must set description")
        return None
    if override.kind == "main" and override.runtime != "typescript":
        issues.append(
            f"{relative_path}: code-first main tools must use typescript runtime"
        )
        return None
    resolved_handler = None
    if override.kind == "main":
        resolved_handler = _validate_repo_handler_reference(
            field_name=f"{relative_path}.handler",
            raw_value=override.handler,
            repo_root=repo_root,
            source_path=relative_path,
            issues=issues,
        )
        if resolved_handler is None:
            return None
    return DiscoveredTool(
        source_name=override.name,
        source_path=relative_path,
        description=override.description,
        input_schema=None,
        input_schema_json=metadata.input_schema_json,
        output_schema=None,
        output_schema_json=metadata.output_schema_json,
        runtime=override.runtime,
        handler=resolved_handler,
        retries=override.retries,
        retry_policy=override.retry_policy,
        timeout_seconds=override.timeout_seconds,
    )


# Deprecated: support existing explicit tools/<name>/tool.yml bundles.
def _load_tool_dir(
    *,
    tool_dir: Path,
    repo_root: Path,
    override: RootToolOverride,
    issues: list[str],
) -> DiscoveredTool | None:
    relative_dir = tool_dir.relative_to(repo_root).as_posix()
    execution_kind = override.kind
    tool_manifest_path = tool_dir / "tool.yml"
    if not tool_manifest_path.is_file():
        issues.append(f"{relative_dir}.tool.yml: tool.yml file is required")
        return None

    tool_data = _load_yaml_mapping(
        tool_manifest_path.read_text(encoding="utf-8"),
        tool_manifest_path,
    )
    _report_unknown_keys(
        tool_data,
        DEPRECATED_TOOL_MANIFEST_FIELDS,
        issues,
        prefix=f"{relative_dir}.tool",
    )
    source_name = coerce_non_empty_string(
        tool_data.get("name"),
        f"{relative_dir}.tool.name",
        issues,
    )
    if source_name in SUPPORTED_MANAGED_BUILTIN_TOOLS:
        issues.append(
            f"{relative_dir}.tool.name: built-in tool name {source_name!r} is reserved"
        )
    description = coerce_non_empty_string(
        tool_data.get("description"),
        f"{relative_dir}.tool.description",
        issues,
    )
    runtime: str | None = None
    if execution_kind == "main":
        runtime = override.runtime
        if runtime is None:
            runtime = coerce_non_empty_string(
                tool_data.get("runtime"),
                f"{relative_dir}.tool.runtime",
                issues,
            )
        elif tool_data.get("runtime") is not None:
            legacy_runtime = coerce_optional_non_empty_string(
                tool_data.get("runtime"), f"{relative_dir}.tool.runtime", issues
            )
            if legacy_runtime and legacy_runtime != runtime:
                issues.append(
                    f"{relative_dir}.tool.runtime: does not match root tool runtime {runtime!r}"
                )
        if runtime and runtime not in ("typescript", "python"):
            issues.append(
                f"{relative_dir}.tool.runtime: expected one of 'typescript', 'python'"
            )
    elif tool_data.get("runtime") is not None:
        issues.append(
            f"{relative_dir}.tool.runtime: external tools must not set runtime"
        )
    input_schema = coerce_non_empty_string(
        tool_data.get("input_schema"),
        f"{relative_dir}.tool.input_schema",
        issues,
    )
    handler: str | None = None
    if execution_kind == "main":
        handler = override.handler
        if handler is None:
            handler = coerce_non_empty_string(
                tool_data.get("handler"),
                f"{relative_dir}.tool.handler",
                issues,
            )
        elif tool_data.get("handler") is not None:
            legacy_handler = coerce_optional_non_empty_string(
                tool_data.get("handler"), f"{relative_dir}.tool.handler", issues
            )
            if legacy_handler and legacy_handler != handler:
                issues.append(
                    f"{relative_dir}.tool.handler: does not match root tool handler {handler!r}"
                )
    elif tool_data.get("handler") is not None:
        issues.append(
            f"{relative_dir}.tool.handler: external tools must not set handler"
        )
    resolved_input_schema = _validate_tool_file_reference(
        field_name=f"{relative_dir}.tool.input_schema",
        raw_value=input_schema,
        tool_dir=tool_dir,
        repo_root=repo_root,
        issues=issues,
    )
    resolved_handler = None
    if execution_kind == "main":
        resolved_handler = _validate_handler_reference(
            field_name=f"{relative_dir}.tool.handler",
            raw_value=handler,
            tool_dir=tool_dir,
            repo_root=repo_root,
            issues=issues,
        )
    resolved_output_schema = None
    if tool_data.get("output_schema") is not None:
        output_schema = coerce_non_empty_string(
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
    if resolved_input_schema is not None:
        _validate_json_schema_file(
            field_name=f"{relative_dir}.tool.input_schema",
            repo_root=repo_root,
            relative_path=resolved_input_schema,
            issues=issues,
        )
    if resolved_output_schema is not None:
        _validate_json_schema_file(
            field_name=f"{relative_dir}.tool.output_schema",
            repo_root=repo_root,
            relative_path=resolved_output_schema,
            issues=issues,
        )
    retries, retry_policy = _parse_tool_retry_config(
        tool_data,
        execution_kind=execution_kind,
        relative_dir=relative_dir,
        override_retries=override.retries,
        override_retry_policy=override.retry_policy,
        issues=issues,
    )
    timeout_seconds = override.timeout_seconds
    if timeout_seconds is None:
        timeout_seconds = optional_positive_int_field(
            f"{relative_dir}.tool.timeout_seconds",
            tool_data.get("timeout_seconds"),
            issues,
        )
    elif tool_data.get("timeout_seconds") is not None:
        legacy_timeout_seconds = optional_positive_int_field(
            f"{relative_dir}.tool.timeout_seconds",
            tool_data.get("timeout_seconds"),
            issues,
        )
        if (
            legacy_timeout_seconds is not None
            and legacy_timeout_seconds != timeout_seconds
        ):
            issues.append(
                f"{relative_dir}.tool.timeout_seconds: does not match root tool timeout_seconds {timeout_seconds!r}"
            )
    if not (source_name and description and resolved_input_schema):
        return None
    if execution_kind == "main" and not (
        runtime in ("typescript", "python") and resolved_handler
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
        retry_policy=retry_policy,
        timeout_seconds=timeout_seconds,
    )


def _build_effective_tools(
    *,
    root_built_in_tools: tuple[BuiltInTool, ...],
    root_tools: tuple[RootToolOverride, ...],
    discovered_tools: Mapping[str, DiscoveredTool],
    issues: list[str],
) -> tuple[list[BuiltInTool], list[CustomTool]]:
    built_in_tools: list[BuiltInTool] = list(root_built_in_tools)
    overrides_by_path: dict[str, RootToolOverride] = {}

    for index, entry in enumerate(root_tools):
        label = f"custom_tools[{index}]"
        if entry.path is None:
            continue
        if entry.name in SUPPORTED_MANAGED_BUILTIN_TOOLS:
            issues.append(
                f"{label}.name: built-in tool name {entry.name!r} is reserved; declare it in built_in_tools"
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
        if override is None:
            continue
        custom_tools.append(
            CustomTool(
                name=override.name,
                source_name=tool.source_name,
                source_path=tool.source_path,
                description=tool.description,
                input_schema=tool.input_schema,
                input_schema_json=tool.input_schema_json,
                output_schema=tool.output_schema,
                output_schema_json=tool.output_schema_json,
                runtime=tool.runtime,
                handler=tool.handler,
                retries=tool.retries,
                retry_policy=tool.retry_policy,
                timeout_seconds=tool.timeout_seconds,
                execution_mode=override.kind,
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


def _build_effective_skills(
    *,
    root_skills: tuple[RootSkillOverride, ...],
    repo_root: Path,
    issues: list[str],
) -> list[BundleSkill]:
    normalized: list[BundleSkill] = []
    for index, entry in enumerate(root_skills):
        label = f"skills[{index}]"
        loaded_skill = _load_skill_dir(
            skill_dir=repo_root / entry.path,
            declared_name=entry.name,
            repo_root=repo_root,
            issues=issues,
            label=label,
        )
        if loaded_skill is not None:
            normalized.append(loaded_skill)
    return normalized


def _build_effective_extensions(
    *,
    root_extensions: tuple[RootExtensionOverride, ...],
    repo_root: Path,
    extensions_declared: bool,
    issues: list[str],
) -> list[BundleExtension]:
    extensions_root = repo_root / "extensions"
    declared_names = {entry.name for entry in root_extensions}
    if extensions_root.exists():
        if not extensions_root.is_dir():
            issues.append("extensions: expected extensions/ to be a directory")
        elif not extensions_declared:
            issues.append(
                "extensions: extensions/ exists but no extensions are declared in dari.yml"
            )
        else:
            for child in sorted(extensions_root.iterdir(), key=lambda path: path.name):
                if child.name.startswith("."):
                    continue
                label = (PurePosixPath("extensions") / child.name).as_posix()
                if not child.is_dir():
                    issues.append(
                        f"{label}: every immediate extensions/ entry must be a directory"
                    )
                    continue
                if child.name not in declared_names:
                    issues.append(
                        f"{label}: extension folder is not declared in dari.yml"
                    )

    normalized: list[BundleExtension] = []
    for index, entry in enumerate(root_extensions):
        label = f"extensions[{index}]"
        loaded_extension = _load_extension_dir(
            extension_dir=repo_root / entry.path,
            declared_name=entry.name,
            repo_root=repo_root,
            issues=issues,
            label=label,
        )
        if loaded_extension is not None:
            normalized.append(loaded_extension)
    return normalized


def _load_extension_dir(
    *,
    extension_dir: Path,
    declared_name: str,
    repo_root: Path,
    issues: list[str],
    label: str,
) -> BundleExtension | None:
    relative_dir = extension_dir.relative_to(repo_root).as_posix()
    if not extension_dir.exists():
        issues.append(f"{label}.path: directory does not exist")
        return None
    if not extension_dir.is_dir():
        issues.append(f"{label}.path: expected a directory")
        return None

    if extension_dir.name != declared_name:
        issues.append(
            f"{label}.name: declared extension name {declared_name!r} did not match directory name {extension_dir.name!r}"
        )
    if not _has_pi_discoverable_extension_entry(extension_dir):
        issues.append(
            f"{relative_dir}: extension directory must contain index.ts, index.js, or package.json with pi.extensions"
        )
        return None
    return BundleExtension(name=declared_name, source_path=relative_dir)


def _has_pi_discoverable_extension_entry(extension_dir: Path) -> bool:
    if (extension_dir / "index.ts").is_file() or (extension_dir / "index.js").is_file():
        return True
    package_json = extension_dir / "package.json"
    if not package_json.is_file():
        return False
    try:
        payload = json.loads(package_json.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return False
    pi_manifest = payload.get("pi") if isinstance(payload, dict) else None
    extensions = (
        pi_manifest.get("extensions") if isinstance(pi_manifest, dict) else None
    )
    return isinstance(extensions, list) and any(
        isinstance(item, str) and item.strip() for item in extensions
    )


def _load_skill_dir(
    *,
    skill_dir: Path,
    declared_name: str,
    repo_root: Path,
    issues: list[str],
    label: str,
) -> BundleSkill | None:
    relative_dir = skill_dir.relative_to(repo_root).as_posix()
    if not skill_dir.exists():
        issues.append(f"{label}.path: directory does not exist")
        return None
    if not skill_dir.is_dir():
        issues.append(f"{label}.path: expected a directory")
        return None

    skill_file_path = skill_dir / "SKILL.md"
    if not skill_file_path.is_file():
        issues.append(f"{relative_dir}/SKILL.md: SKILL.md file is required")
        return None

    try:
        skill_text = skill_file_path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        issues.append(f"{relative_dir}/SKILL.md: file must be valid UTF-8 text")
        return None

    frontmatter = _parse_markdown_frontmatter(
        skill_text,
        relative_dir=relative_dir,
        issues=issues,
    )
    if frontmatter is None:
        return None

    name = _parse_skill_name(
        frontmatter.get("name"),
        skill_dir.name,
        issues,
        relative_dir,
    )
    description = coerce_non_empty_string(
        frontmatter.get("description"),
        f"{relative_dir}/SKILL.md.description",
        issues,
    )
    if not description:
        issues.append(f"{relative_dir}/SKILL.md.description: description is required")
    if name and declared_name and name != declared_name:
        issues.append(
            f"{label}.name: declared skill name {declared_name!r} did not match effective skill name {name!r}"
        )
    if description and len(description) > SKILL_DESCRIPTION_MAX_LENGTH:
        issues.append(
            f"{relative_dir}/SKILL.md.description: description must be at most {SKILL_DESCRIPTION_MAX_LENGTH} characters"
        )
    disable_model_invocation = optional_bool_field(
        frontmatter.get("disable-model-invocation"),
        field_name=f"{relative_dir}/SKILL.md.disable-model-invocation",
        issues=issues,
    )
    if not name or not description:
        return None

    return BundleSkill(
        name=name,
        source_path=relative_dir,
        skill_file=skill_file_path.relative_to(repo_root).as_posix(),
        description=description,
        disable_model_invocation=disable_model_invocation,
    )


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


def _validate_repo_handler_reference(
    *,
    field_name: str,
    raw_value: str | None,
    repo_root: Path,
    source_path: str,
    issues: list[str],
) -> str | None:
    if raw_value is None:
        issues.append(f"{field_name}: expected a '<module-or-path>:<export>' reference")
        return None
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
    if not _path_descends_from_source_path(
        normalized,
        source_path=source_path,
        field_name=field_name,
        issues=issues,
    ):
        return None
    target_path = repo_root / normalized
    if not target_path.is_file():
        issues.append(f"{field_name}: handler target file does not exist")
        return None
    return f"{target_path.relative_to(repo_root).as_posix()}:{export_name.strip()}"


def _path_descends_from_source_path(
    file_path: str,
    *,
    source_path: str,
    field_name: str,
    issues: list[str],
) -> bool:
    source_prefix = PurePosixPath(source_path)
    candidate = PurePosixPath(file_path)
    if not candidate.is_relative_to(source_prefix):
        issues.append(f"{field_name}: must point inside {source_path!r}")
        return False
    if candidate == source_prefix and not source_prefix.suffix:
        issues.append(f"{field_name}: must point to a file inside {source_path!r}")
        return False
    return True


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


def _validate_json_schema_file(
    *,
    field_name: str,
    repo_root: Path,
    relative_path: str,
    issues: list[str],
) -> None:
    schema_path = repo_root / relative_path
    try:
        parsed = json.loads(schema_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        issues.append(f"{field_name}: referenced file must contain valid JSON")
        return
    validation_error = check_json_schema(parsed, label=field_name)
    if validation_error is not None:
        issues.append(validation_error)


def _normalize_relative_path(
    value: Any,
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


def _parse_markdown_frontmatter(
    raw_text: str,
    *,
    relative_dir: str,
    issues: list[str],
) -> dict[str, Any] | None:
    if not raw_text.startswith("---\n"):
        return {}
    _, _, remainder = raw_text.partition("---\n")
    frontmatter_text, separator, _ = remainder.partition("\n---\n")
    if separator != "\n---\n":
        issues.append(f"{relative_dir}/SKILL.md: invalid frontmatter block")
        return None
    try:
        loaded = yaml.safe_load(frontmatter_text)
    except yaml.YAMLError as exc:
        issues.append(f"{relative_dir}/SKILL.md: invalid YAML frontmatter: {exc}")
        return None
    if loaded is None:
        frontmatter = {}
    elif isinstance(loaded, Mapping):
        frontmatter = {
            str(key): value for key, value in loaded.items() if isinstance(key, str)
        }
    else:
        issues.append(f"{relative_dir}/SKILL.md: frontmatter must be a mapping")
        return None
    return {
        key: value
        for key, value in frontmatter.items()
        if key in SKILL_FRONTMATTER_FIELDS
    }


def _parse_skill_name(
    value: Any,
    default_name: str,
    issues: list[str],
    relative_dir: str,
) -> str:
    field_name = f"{relative_dir}/SKILL.md.name"
    if value is None:
        name = default_name
    else:
        name = coerce_non_empty_string(value, field_name, issues) or default_name
        if name != default_name:
            issues.append(
                f"{field_name}: skill name must match parent directory name {default_name!r}"
            )
    if len(name) > SKILL_NAME_MAX_LENGTH:
        issues.append(
            f"{field_name}: skill name must be at most {SKILL_NAME_MAX_LENGTH} characters"
        )
    if not SKILL_NAME_PATTERN.fullmatch(name):
        issues.append(
            f"{field_name}: skill name must contain only lowercase letters, numbers, and single hyphens"
        )
    return name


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
