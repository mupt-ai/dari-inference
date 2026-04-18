"""Typed manifest contracts shared across API, application, and execution."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Any, Literal

from agent_host.domain import ExecutionBackendProvider

from .environment_variables import (
    normalize_environment_variable_name as _normalize_environment_variable_name,
)

SUPPORTED_HARNESSES = ("pi",)
SUPPORTED_TOOL_RUNTIMES = ("typescript", "python")
ROOT_FIELDS = {
    "name",
    "harness",
    "instructions",
    "runtime",
    "sandbox",
    "llm",
    "built_in_tools",
    "custom_tools",
    "skills",
    "secrets",
    "env",
}
INSTRUCTIONS_FIELDS = {"system"}
RUNTIME_FIELDS = {"dockerfile"}
SANDBOX_FIELDS = {"provider", "provider_api_key_secret"}
LLM_FIELDS = {"model", "base_url", "api_key_secret"}
BUILT_IN_TOOL_FIELDS = {"name", "execution_mode"}
CUSTOM_TOOL_FIELDS = {
    "name",
    "source_name",
    "source_path",
    "description",
    "input_schema",
    "output_schema",
    "runtime",
    "handler",
    "retries",
    "timeout_seconds",
    "execution_mode",
}
SKILL_FIELDS = {
    "name",
    "source_path",
    "skill_file",
    "description",
    "disable_model_invocation",
}
LEGACY_TOP_LEVEL_FIELDS = {
    "name",
    "sdk",
    "entrypoint",
    "runtime",
    "retries",
    "secrets",
    "env",
}
LEGACY_RUNTIME_FIELDS = {"language", "version", "timeout_seconds"}
EXECUTION_MODES = ("client", "main")
BUILT_IN_EXECUTION_MODES = ("main",)
OPENAI_API_KEY_ENV_NAME = "OPENAI_API_KEY"


@dataclass(frozen=True, slots=True)
class BundleInstructions:
    """Normalized instruction references for one managed bundle."""

    system: str

    @classmethod
    def from_object(cls, value: object) -> BundleInstructions:
        if not isinstance(value, Mapping):
            raise ValueError("Manifest instructions must be a mapping.")
        _reject_unknown_keys(value, INSTRUCTIONS_FIELDS, context="instructions")
        system = _require_non_empty_string(
            value.get("system"), label="instructions.system"
        )
        _normalize_relative_path(system, label="instructions.system")
        return cls(system=system)

    def to_dict(self) -> dict[str, str]:
        return {"system": self.system}


@dataclass(frozen=True, slots=True)
class ManifestRuntime:
    """Runtime metadata preserved with one published version."""

    dockerfile: str | None = None
    language: str | None = None
    version: str | None = None
    timeout_seconds: int | None = None

    @classmethod
    def from_object(cls, value: object) -> ManifestRuntime | None:
        if value is None:
            return None
        if not isinstance(value, Mapping):
            raise ValueError("Manifest runtime must be a mapping.")

        if "dockerfile" in value:
            _reject_unknown_keys(value, RUNTIME_FIELDS, context="runtime")
            dockerfile_raw = value.get("dockerfile")
            if dockerfile_raw is None:
                return cls()
            dockerfile = _require_non_empty_string(
                dockerfile_raw,
                label="runtime.dockerfile",
            )
            if dockerfile != "Dockerfile":
                raise ValueError(
                    "Manifest runtime.dockerfile must be exactly 'Dockerfile'."
                )
            return cls(dockerfile="Dockerfile")

        if not (set(value.keys()) & LEGACY_RUNTIME_FIELDS):
            _reject_unknown_keys(value, RUNTIME_FIELDS, context="runtime")
            return cls()

        _reject_unknown_keys(value, LEGACY_RUNTIME_FIELDS, context="runtime")
        return cls(
            language=_optional_manifest_string(
                value.get("language"),
                label="runtime.language",
            ),
            version=_optional_manifest_string(
                value.get("version"),
                label="runtime.version",
            ),
            timeout_seconds=_optional_positive_int(
                value.get("timeout_seconds"),
                label="runtime.timeout_seconds",
            ),
        )

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {}
        if self.dockerfile is not None:
            payload["dockerfile"] = self.dockerfile
            return payload
        if self.language is not None:
            payload["language"] = self.language
        if self.version is not None:
            payload["version"] = self.version
        if self.timeout_seconds is not None:
            payload["timeout_seconds"] = self.timeout_seconds
        return payload


@dataclass(frozen=True, slots=True)
class ManifestLlm:
    """Provider-compatible LLM settings for one managed bundle."""

    model: str
    base_url: str
    api_key_secret: str

    @classmethod
    def from_object(cls, value: object) -> ManifestLlm | None:
        if value is None:
            return None
        if not isinstance(value, Mapping):
            raise ValueError("Manifest llm must be a mapping.")
        _reject_unknown_keys(value, LLM_FIELDS, context="llm")
        return cls(
            model=_require_non_empty_string(value.get("model"), label="llm.model"),
            base_url=_require_non_empty_string(
                value.get("base_url"), label="llm.base_url"
            ),
            api_key_secret=_require_environment_variable_name(
                value.get("api_key_secret"),
                label="llm.api_key_secret",
            ),
        )

    def to_dict(self) -> dict[str, str]:
        return {
            "model": self.model,
            "base_url": self.base_url,
            "api_key_secret": self.api_key_secret,
        }


@dataclass(frozen=True, slots=True)
class ManifestSandbox:
    """Sandbox provider settings for one managed bundle."""

    provider: ExecutionBackendProvider
    provider_api_key_secret: str

    @classmethod
    def from_object(cls, value: object) -> "ManifestSandbox | None":
        if value is None:
            return None
        if not isinstance(value, Mapping):
            raise ValueError("Manifest sandbox must be a mapping.")
        _reject_unknown_keys(value, SANDBOX_FIELDS, context="sandbox")
        provider_raw = _require_non_empty_string(
            value.get("provider"),
            label="sandbox.provider",
        )
        try:
            provider = ExecutionBackendProvider(provider_raw)
        except ValueError as exc:
            raise ValueError(
                "Manifest sandbox.provider must be one of "
                + ", ".join(repr(item.value) for item in ExecutionBackendProvider)
                + "."
            ) from exc
        if provider is not ExecutionBackendProvider.E2B:
            raise ValueError(
                f"Manifest sandbox.provider {provider.value!r} is not supported yet."
            )
        return cls(
            provider=provider,
            provider_api_key_secret=_require_environment_variable_name(
                value.get("provider_api_key_secret"),
                label="sandbox.provider_api_key_secret",
            ),
        )

    def to_dict(self) -> dict[str, str]:
        return {
            "provider": self.provider.value,
            "provider_api_key_secret": self.provider_api_key_secret,
        }


@dataclass(frozen=True, slots=True)
class RetryPolicy:
    """Legacy retry settings preserved for old stored manifests."""

    max_attempts: int | None = None

    @classmethod
    def from_object(cls, value: object) -> RetryPolicy | None:
        if value is None:
            return None
        if not isinstance(value, Mapping):
            raise ValueError("Manifest retries must be a mapping.")
        raw_value = value.get("max_attempts")
        return cls(
            max_attempts=_optional_positive_int(
                raw_value,
                label="retries.max_attempts",
            )
        )

    def to_dict(self) -> dict[str, int]:
        if self.max_attempts is None:
            return {}
        return {"max_attempts": self.max_attempts}


@dataclass(frozen=True, slots=True)
class BuiltInTool:
    """One built-in/default tool exposed to the runtime."""

    name: str
    execution_mode: Literal["main"]

    @classmethod
    def from_object(cls, value: object, *, label: str) -> BuiltInTool:
        if not isinstance(value, Mapping):
            raise ValueError(f"Manifest {label} must be an object.")
        _reject_unknown_keys(value, BUILT_IN_TOOL_FIELDS, context=label)
        name = _require_non_empty_string(value.get("name"), label=f"{label}.name")
        execution_mode = _require_non_empty_string(
            value.get("execution_mode"),
            label=f"{label}.execution_mode",
        )
        if execution_mode not in BUILT_IN_EXECUTION_MODES:
            raise ValueError(f"Manifest {label}.execution_mode must be 'main'.")
        return cls(name=name, execution_mode=execution_mode)  # type: ignore[arg-type]

    def to_dict(self) -> dict[str, str]:
        return {
            "name": self.name,
            "execution_mode": self.execution_mode,
        }


@dataclass(frozen=True, slots=True)
class CustomTool:
    """One discovered custom tool in the normalized full-bundle payload."""

    name: str
    source_name: str
    source_path: str
    description: str
    input_schema: str
    runtime: Literal["typescript", "python"]
    handler: str
    execution_mode: Literal["client", "main"]
    output_schema: str | None = None
    retries: int | None = None
    timeout_seconds: int | None = None

    @classmethod
    def from_object(cls, value: object, *, label: str) -> CustomTool:
        if not isinstance(value, Mapping):
            raise ValueError(f"Manifest {label} must be an object.")
        _reject_unknown_keys(value, CUSTOM_TOOL_FIELDS, context=label)
        name = _require_non_empty_string(value.get("name"), label=f"{label}.name")
        source_name = _require_non_empty_string(
            value.get("source_name"),
            label=f"{label}.source_name",
        )
        source_path = _normalize_relative_path(
            _require_non_empty_string(
                value.get("source_path"),
                label=f"{label}.source_path",
            ),
            label=f"{label}.source_path",
        )
        if not PurePosixPath(source_path).is_relative_to(PurePosixPath("tools")):
            raise ValueError(f"Manifest {label}.source_path must point under tools/.")
        description = _require_non_empty_string(
            value.get("description"),
            label=f"{label}.description",
        )
        input_schema = _normalize_relative_path(
            _require_non_empty_string(
                value.get("input_schema"),
                label=f"{label}.input_schema",
            ),
            label=f"{label}.input_schema",
        )
        _ensure_descends_from_source_path(
            input_schema,
            source_path=source_path,
            label=f"{label}.input_schema",
        )
        raw_output_schema = value.get("output_schema")
        output_schema = None
        if raw_output_schema is not None:
            output_schema = _normalize_relative_path(
                _require_non_empty_string(
                    raw_output_schema,
                    label=f"{label}.output_schema",
                ),
                label=f"{label}.output_schema",
            )
            _ensure_descends_from_source_path(
                output_schema,
                source_path=source_path,
                label=f"{label}.output_schema",
            )

        runtime = _require_non_empty_string(
            value.get("runtime"), label=f"{label}.runtime"
        )
        if runtime not in SUPPORTED_TOOL_RUNTIMES:
            raise ValueError(
                "Manifest "
                f"{label}.runtime must be one of "
                + ", ".join(repr(item) for item in SUPPORTED_TOOL_RUNTIMES)
                + "."
            )

        handler = _normalize_handler_reference(
            value.get("handler"),
            label=f"{label}.handler",
            source_path=source_path,
        )
        execution_mode = _require_non_empty_string(
            value.get("execution_mode"),
            label=f"{label}.execution_mode",
        )
        if execution_mode not in EXECUTION_MODES:
            raise ValueError(
                "Manifest "
                f"{label}.execution_mode must be one of "
                + ", ".join(repr(item) for item in EXECUTION_MODES)
                + "."
            )

        retries = _optional_positive_int(value.get("retries"), label=f"{label}.retries")
        timeout_seconds = _optional_positive_int(
            value.get("timeout_seconds"),
            label=f"{label}.timeout_seconds",
        )
        return cls(
            name=name,
            source_name=source_name,
            source_path=source_path,
            description=description,
            input_schema=input_schema,
            output_schema=output_schema,
            runtime=runtime,  # type: ignore[arg-type]
            handler=handler,
            execution_mode=execution_mode,  # type: ignore[arg-type]
            retries=retries,
            timeout_seconds=timeout_seconds,
        )

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "name": self.name,
            "source_name": self.source_name,
            "source_path": self.source_path,
            "description": self.description,
            "input_schema": self.input_schema,
            "runtime": self.runtime,
            "handler": self.handler,
            "execution_mode": self.execution_mode,
        }
        if self.output_schema is not None:
            payload["output_schema"] = self.output_schema
        if self.retries is not None:
            payload["retries"] = self.retries
        if self.timeout_seconds is not None:
            payload["timeout_seconds"] = self.timeout_seconds
        return payload


@dataclass(frozen=True, slots=True)
class BundleSkill:
    """One normalized bundle skill bundled with a managed version."""

    name: str
    source_path: str
    skill_file: str
    description: str
    disable_model_invocation: bool | None = None

    @classmethod
    def from_object(cls, value: object, *, label: str) -> BundleSkill:
        if not isinstance(value, Mapping):
            raise ValueError(f"Manifest {label} must be an object.")
        _reject_unknown_keys(value, SKILL_FIELDS, context=label)
        name = _require_non_empty_string(value.get("name"), label=f"{label}.name")
        source_path = _normalize_relative_path(
            _require_non_empty_string(
                value.get("source_path"),
                label=f"{label}.source_path",
            ),
            label=f"{label}.source_path",
        )
        if not PurePosixPath(source_path).is_relative_to(PurePosixPath("skills")):
            raise ValueError(f"Manifest {label}.source_path must point under skills/.")
        skill_file = _normalize_relative_path(
            _require_non_empty_string(
                value.get("skill_file"),
                label=f"{label}.skill_file",
            ),
            label=f"{label}.skill_file",
        )
        _ensure_descends_from_source_path(
            skill_file,
            source_path=source_path,
            label=f"{label}.skill_file",
        )
        if PurePosixPath(skill_file).name != "SKILL.md":
            raise ValueError(f"Manifest {label}.skill_file must point to SKILL.md.")
        description = _require_non_empty_string(
            value.get("description"),
            label=f"{label}.description",
        )
        return cls(
            name=name,
            source_path=source_path,
            skill_file=skill_file,
            description=description,
            disable_model_invocation=_optional_bool(
                value.get("disable_model_invocation"),
                label=f"{label}.disable_model_invocation",
            ),
        )

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "name": self.name,
            "source_path": self.source_path,
            "skill_file": self.skill_file,
            "description": self.description,
        }
        if self.disable_model_invocation is not None:
            payload["disable_model_invocation"] = self.disable_model_invocation
        return payload


@dataclass(frozen=True, slots=True)
class AgentManifest:
    """Typed manifest shape used after transport parsing."""

    name: str | None = None
    harness: str | None = None
    instructions: BundleInstructions | None = None
    runtime: ManifestRuntime | None = None
    sandbox: ManifestSandbox | None = None
    llm: ManifestLlm | None = None
    built_in_tools: tuple[BuiltInTool, ...] = ()
    custom_tools: tuple[CustomTool, ...] = ()
    skills: tuple[BundleSkill, ...] = ()
    secrets: tuple[str, ...] = ()
    env: dict[str, str] = field(default_factory=dict)
    legacy_entrypoint: str | None = None
    legacy_retries: RetryPolicy | None = None

    @property
    def sdk(self) -> str | None:
        """Compatibility alias for older execution code."""
        return self.harness

    @property
    def entrypoint(self) -> str | None:
        """Compatibility accessor for older execution code."""
        return self.legacy_entrypoint

    @classmethod
    def from_object(cls, value: object) -> AgentManifest:
        if not isinstance(value, Mapping):
            raise ValueError("Manifest must be a mapping.")
        return cls.from_mapping(value)

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> AgentManifest:
        return cls._from_new_mapping(value)

    @classmethod
    def from_stored_object(cls, value: object) -> AgentManifest:
        if not isinstance(value, Mapping):
            raise ValueError("Manifest must be a mapping.")
        mapping = {
            str(key): item for key, item in value.items() if isinstance(key, str)
        }
        if _looks_like_managed_bundle_manifest(mapping):
            return cls._from_new_mapping(mapping)
        return cls._from_legacy_mapping(mapping, preserve_legacy_env_keys=True)

    @classmethod
    def _from_new_mapping(cls, value: Mapping[str, Any]) -> AgentManifest:
        _reject_unknown_keys(value, ROOT_FIELDS, context="manifest")
        name = _require_non_empty_string(value.get("name"), label="name")
        harness = _require_non_empty_string(value.get("harness"), label="harness")
        if harness not in SUPPORTED_HARNESSES:
            raise ValueError(
                "Manifest harness must be one of "
                + ", ".join(repr(item) for item in SUPPORTED_HARNESSES)
                + "."
            )
        instructions = BundleInstructions.from_object(value.get("instructions"))
        runtime = ManifestRuntime.from_object(value.get("runtime"))
        sandbox = ManifestSandbox.from_object(value.get("sandbox"))
        llm = ManifestLlm.from_object(value.get("llm"))
        if sandbox is None:
            raise ValueError(
                "Manifest sandbox block is required "
                "(provider + provider_api_key_secret)."
            )

        built_in_tools = _parse_built_in_tools(value.get("built_in_tools"))
        custom_tools = _parse_custom_tools(value.get("custom_tools"))
        skills = _parse_skills(value.get("skills"))
        _reject_duplicate_tool_names(built_in_tools, custom_tools)
        _reject_duplicate_custom_tool_paths(custom_tools)
        _reject_duplicate_skill_names(skills)
        _reject_duplicate_skill_paths(skills)

        env = _parse_manifest_env(value.get("env"), preserve_legacy_env_keys=False)
        secrets = _parse_manifest_secrets(value.get("secrets"))
        overlap = sorted(set(env) & set(secrets))
        if overlap:
            raise ValueError(
                "Manifest secret names must not overlap env keys: " + ", ".join(overlap)
            )
        _validate_llm_references(llm=llm, secrets=secrets, env=env)
        _validate_sandbox_references(sandbox=sandbox, secrets=secrets)

        return cls(
            name=name,
            harness=harness,
            instructions=instructions,
            runtime=runtime,
            sandbox=sandbox,
            llm=llm,
            built_in_tools=built_in_tools,
            custom_tools=custom_tools,
            skills=skills,
            secrets=secrets,
            env=env,
        )

    @classmethod
    def _from_legacy_mapping(
        cls,
        value: Mapping[str, Any],
        *,
        preserve_legacy_env_keys: bool,
    ) -> AgentManifest:
        harness = _optional_manifest_string(value.get("sdk"), label="sdk")
        if harness not in (None, "pi"):
            raise ValueError("Manifest sdk must be 'pi'.")

        env = _parse_manifest_env(
            value.get("env"),
            preserve_legacy_env_keys=preserve_legacy_env_keys,
        )
        secrets = _parse_manifest_secrets(value.get("secrets"))
        overlap = sorted(set(env) & set(secrets))
        if overlap:
            raise ValueError(
                "Manifest secret names must not overlap env keys: " + ", ".join(overlap)
            )

        return cls(
            name=_optional_manifest_string(value.get("name"), label="name"),
            harness=harness,
            legacy_entrypoint=_optional_manifest_string(
                value.get("entrypoint"),
                label="entrypoint",
            ),
            runtime=ManifestRuntime.from_object(value.get("runtime")),
            legacy_retries=RetryPolicy.from_object(value.get("retries")),
            secrets=secrets,
            env=env,
        )

    def to_dict(self) -> dict[str, Any]:
        if (
            self.instructions is not None
            or self.llm is not None
            or self.built_in_tools
            or self.custom_tools
            or self.skills
        ):
            payload: dict[str, Any] = {
                "name": self.name,
                "harness": self.harness,
                "instructions": (
                    None if self.instructions is None else self.instructions.to_dict()
                ),
                "runtime": None if self.runtime is None else self.runtime.to_dict(),
                "built_in_tools": [tool.to_dict() for tool in self.built_in_tools],
                "custom_tools": [tool.to_dict() for tool in self.custom_tools],
                "skills": [skill.to_dict() for skill in self.skills],
            }
            if self.sandbox is not None:
                payload["sandbox"] = self.sandbox.to_dict()
            if self.llm is not None:
                payload["llm"] = self.llm.to_dict()
            if self.secrets:
                payload["secrets"] = list(self.secrets)
            if self.env:
                payload["env"] = dict(self.env)
            return payload

        payload: dict[str, Any] = {}
        if self.name is not None:
            payload["name"] = self.name
        if self.harness is not None:
            payload["sdk"] = self.harness
        if self.legacy_entrypoint is not None:
            payload["entrypoint"] = self.legacy_entrypoint
        if self.runtime is not None:
            runtime_payload = self.runtime.to_dict()
            if runtime_payload:
                payload["runtime"] = runtime_payload
        if self.legacy_retries is not None:
            retries_payload = self.legacy_retries.to_dict()
            if retries_payload:
                payload["retries"] = retries_payload
        if self.secrets:
            payload["secrets"] = list(self.secrets)
        if self.env:
            payload["env"] = dict(self.env)
        return payload


def _looks_like_managed_bundle_manifest(value: Mapping[str, Any]) -> bool:
    return any(
        key in value
        for key in (
            "harness",
            "instructions",
            "built_in_tools",
            "custom_tools",
            "skills",
        )
    )


def _parse_built_in_tools(value: object) -> tuple[BuiltInTool, ...]:
    if value is None:
        raise ValueError("Manifest built_in_tools is required.")
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes, bytearray)):
        raise ValueError("Manifest built_in_tools must be a list.")
    return tuple(
        BuiltInTool.from_object(item, label=f"built_in_tools[{index}]")
        for index, item in enumerate(value)
    )


def _parse_custom_tools(value: object) -> tuple[CustomTool, ...]:
    if value is None:
        raise ValueError("Manifest custom_tools is required.")
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes, bytearray)):
        raise ValueError("Manifest custom_tools must be a list.")
    return tuple(
        CustomTool.from_object(item, label=f"custom_tools[{index}]")
        for index, item in enumerate(value)
    )


def _parse_skills(value: object) -> tuple[BundleSkill, ...]:
    if value is None:
        return ()
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes, bytearray)):
        raise ValueError("Manifest skills must be a list.")
    return tuple(
        BundleSkill.from_object(item, label=f"skills[{index}]")
        for index, item in enumerate(value)
    )


def _reject_duplicate_tool_names(
    built_in_tools: Sequence[BuiltInTool],
    custom_tools: Sequence[CustomTool],
) -> None:
    seen: set[str] = set()
    for tool in [*built_in_tools, *custom_tools]:
        if tool.name in seen:
            raise ValueError(f"Manifest declares duplicate tool name {tool.name!r}.")
        seen.add(tool.name)


def _reject_duplicate_custom_tool_paths(custom_tools: Sequence[CustomTool]) -> None:
    seen: set[str] = set()
    for tool in custom_tools:
        if tool.source_path in seen:
            raise ValueError(
                f"Manifest declares duplicate custom tool source_path {tool.source_path!r}."
            )
        seen.add(tool.source_path)


def _reject_duplicate_skill_names(skills: Sequence[BundleSkill]) -> None:
    seen: set[str] = set()
    for skill in skills:
        if skill.name in seen:
            raise ValueError(f"Manifest declares duplicate skill name {skill.name!r}.")
        seen.add(skill.name)


def _reject_duplicate_skill_paths(skills: Sequence[BundleSkill]) -> None:
    seen: set[str] = set()
    for skill in skills:
        if skill.source_path in seen:
            raise ValueError(
                f"Manifest declares duplicate skill source_path {skill.source_path!r}."
            )
        seen.add(skill.source_path)


def _optional_manifest_string(value: object, *, label: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"Manifest {label} must be a string.")
    stripped = value.strip()
    return stripped or None


def _require_non_empty_string(value: object, *, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Manifest {label} must be a non-empty string.")
    return value.strip()


def _require_environment_variable_name(value: object, *, label: str) -> str:
    return _normalize_environment_variable_name(
        value,
        non_string_error=f"Manifest {label} must be a string.",
        invalid_error=lambda invalid_value: (
            f"Manifest {label} {invalid_value!r} must match ^[A-Z_][A-Z0-9_]*$."
        ),
    )


def _optional_positive_int(value: object, *, label: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"Manifest {label} must be a positive integer.")
    return value


def _optional_bool(value: object, *, label: str) -> bool | None:
    if value is None:
        return None
    if not isinstance(value, bool):
        raise ValueError(f"Manifest {label} must be a boolean.")
    return value


def _parse_manifest_env(
    value: object,
    *,
    preserve_legacy_env_keys: bool,
) -> dict[str, str]:
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise ValueError("Manifest env must be a mapping of string values.")

    resolved: dict[str, str] = {}
    for raw_name, raw_value in value.items():
        if not isinstance(raw_name, str):
            raise ValueError("Manifest env keys must be strings.")
        name = (
            raw_name
            if preserve_legacy_env_keys
            else _normalize_environment_variable_name(
                raw_name,
                non_string_error="Manifest env keys must be strings.",
                invalid_error=lambda invalid_value: (
                    f"Manifest env key {invalid_value!r} must match ^[A-Z_][A-Z0-9_]*$."
                ),
            )
        )
        if not isinstance(raw_value, str):
            raise ValueError(f"Manifest env value for {name!r} must be a string.")
        if name in resolved:
            raise ValueError(f"Manifest env declares duplicate key {name!r}.")
        resolved[name] = raw_value
    return resolved


def _parse_manifest_secrets(value: object) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list):
        raise ValueError("Manifest secrets must be a list of env-var-safe names.")

    resolved: list[str] = []
    seen: set[str] = set()
    for raw_name in value:
        name = _normalize_environment_variable_name(
            raw_name,
            non_string_error="Manifest secret names must be strings.",
            invalid_error=lambda invalid_value: (
                f"Manifest secret name {invalid_value!r} must match ^[A-Z_][A-Z0-9_]*$."
            ),
        )
        if name in seen:
            raise ValueError(f"Manifest declares duplicate secret name {name!r}.")
        seen.add(name)
        resolved.append(name)
    return tuple(resolved)


def _validate_llm_references(
    *,
    llm: ManifestLlm | None,
    secrets: Sequence[str],
    env: Mapping[str, str],
) -> None:
    if llm is None:
        return
    if llm.api_key_secret in secrets:
        raise ValueError("Manifest llm.api_key_secret must not also appear in secrets.")
    if OPENAI_API_KEY_ENV_NAME in secrets:
        raise ValueError(
            "Manifest secrets must not include 'OPENAI_API_KEY' when llm is configured."
        )
    if OPENAI_API_KEY_ENV_NAME in env:
        raise ValueError(
            "Manifest env must not set 'OPENAI_API_KEY' when llm is configured."
        )


def _validate_sandbox_references(
    *,
    sandbox: ManifestSandbox | None,
    secrets: Sequence[str],
) -> None:
    if sandbox is None:
        return
    if sandbox.provider_api_key_secret in secrets:
        raise ValueError(
            "Manifest sandbox.provider_api_key_secret must not also appear in secrets."
        )


def _reject_unknown_keys(
    value: Mapping[str, Any],
    known_fields: set[str],
    *,
    context: str,
) -> None:
    unsupported = sorted(key for key in value if key not in known_fields)
    if unsupported:
        quoted = ", ".join(repr(key) for key in unsupported)
        raise ValueError(f"Manifest {context} contains unsupported fields: {quoted}.")


def _normalize_relative_path(value: str, *, label: str) -> str:
    candidate = PurePosixPath(value)
    if candidate.is_absolute():
        raise ValueError(f"Manifest {label} must be a relative path.")
    if not candidate.parts or any(part in {"", ".", ".."} for part in candidate.parts):
        raise ValueError(
            f"Manifest {label} must not contain '.', '..', or empty path segments."
        )
    return candidate.as_posix()


def _ensure_descends_from_source_path(
    file_path: str,
    *,
    source_path: str,
    label: str,
) -> None:
    source_prefix = PurePosixPath(source_path)
    candidate = PurePosixPath(file_path)
    if not candidate.is_relative_to(source_prefix):
        raise ValueError(f"Manifest {label} must point inside {source_path!r}.")
    if candidate == source_prefix:
        raise ValueError(
            f"Manifest {label} must point to a file inside {source_path!r}."
        )


def _normalize_handler_reference(
    value: object,
    *,
    label: str,
    source_path: str,
) -> str:
    if not isinstance(value, str):
        raise ValueError(
            f"Manifest {label} must be a '<module-or-path>:<export>' string."
        )
    module_path, separator, export_name = value.partition(":")
    if (
        separator != ":"
        or not module_path.strip()
        or not export_name.strip()
        or ":" in export_name
    ):
        raise ValueError(
            f"Manifest {label} must be a '<module-or-path>:<export>' reference."
        )
    normalized_module = _normalize_relative_path(module_path.strip(), label=label)
    _ensure_descends_from_source_path(
        normalized_module,
        source_path=source_path,
        label=label,
    )
    return f"{normalized_module}:{export_name.strip()}"
