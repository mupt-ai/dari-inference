"""Typed manifest contracts shared across API, application, and execution."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import PurePosixPath
import re
from typing import Any, Literal

from agent_host.domain import ExecutionBackendProvider, normalize_storage_binding_name

from .runtime import RuntimeCustomServerConfig
from .harnesses import require_harness_definition
from .model_backend import (
    AgentModelBackend,
    manifest_model_backend_from_object,
    model_backend_to_dict,
)
from .json_schema_validation import check_json_schema
from .manifest_constants import (
    BUILT_IN_EXECUTION_MODES,
    BUILT_IN_TOOL_FIELDS,
    CUSTOM_TOOL_FIELDS,
    DEFAULT_LLM_RETRY_POLICY_BACKOFF_COEFFICIENT,
    DEFAULT_LLM_RETRY_POLICY_INITIAL_INTERVAL_SECONDS,
    DEFAULT_LLM_RETRY_POLICY_MAXIMUM_ATTEMPTS,
    DEFAULT_LLM_RETRY_POLICY_MAXIMUM_INTERVAL_SECONDS,
    EXECUTION_MODES,
    EXTENSION_FIELDS,
    HARNESS_FIELDS,
    CUSTOM_RUNTIME_SERVER_FIELDS,
    FLUE_HARNESS_FIELDS,
    INSTRUCTIONS_FIELDS,
    LLM_FIELDS,
    LLM_OPTION_FIELDS,
    RETRY_POLICY_FIELDS,
    MAX_LLM_RETRY_POLICY_BACKOFF_COEFFICIENT,
    MAX_LLM_RETRY_POLICY_INTERVAL_SECONDS,
    MAX_LLM_RETRY_POLICY_MAXIMUM_ATTEMPTS,
    ROOT_FIELDS,
    SANDBOX_FIELDS,
    SANDBOX_PACKAGES_FIELDS,
    SANDBOX_RESOURCES_FIELDS,
    SANDBOX_RUNTIMES_FIELDS,
    SANDBOX_SETUP_FIELDS,
    SKILL_FIELDS,
    SUPPORTED_BUILT_IN_TOOL_NAMES,
    SUPPORTED_HARNESS_PROTOCOLS,
    SUPPORTED_LLM_PROVIDERS,
    SUPPORTED_TOOL_RUNTIMES,
)
from .manifest_type_helpers import (
    normalize_relative_path as _normalize_relative_path,
    optional_bool as _optional_bool,
    optional_bounded_float as _optional_bounded_float,
    optional_bounded_int as _optional_bounded_int,
    optional_environment_variable_name as _optional_environment_variable_name,
    optional_non_empty_string as _optional_non_empty_string,
    optional_positive_int as _optional_positive_int,
    parse_sandbox_dockerfile as _parse_sandbox_dockerfile,
    parse_sandbox_env as _parse_sandbox_env,
    parse_sandbox_secrets as _parse_sandbox_secrets,
    reject_unknown_keys as _reject_unknown_keys,
    require_non_empty_string as _require_non_empty_string,
)


@dataclass(frozen=True, slots=True)
class BundleInstructions:
    """Normalized instruction references for one managed bundle."""

    system: str

    @classmethod
    def from_object(cls, value: Any) -> BundleInstructions:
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
class ManifestRetryPolicy:
    """Retry policy for manifest-defined operations."""

    maximum_attempts: int = DEFAULT_LLM_RETRY_POLICY_MAXIMUM_ATTEMPTS
    initial_interval_seconds: int = DEFAULT_LLM_RETRY_POLICY_INITIAL_INTERVAL_SECONDS
    backoff_coefficient: float = DEFAULT_LLM_RETRY_POLICY_BACKOFF_COEFFICIENT
    maximum_interval_seconds: int = DEFAULT_LLM_RETRY_POLICY_MAXIMUM_INTERVAL_SECONDS

    @classmethod
    def default(cls) -> ManifestRetryPolicy:
        return cls()

    @classmethod
    def from_object(
        cls,
        value: Any,
        *,
        label: str = "llm.retry_policy",
    ) -> ManifestRetryPolicy:
        if value is None:
            return cls.default()
        if not isinstance(value, Mapping):
            raise ValueError(f"Manifest {label} must be a mapping.")
        _reject_unknown_keys(value, RETRY_POLICY_FIELDS, context=label)
        maximum_attempts = _optional_bounded_int(
            value.get("maximum_attempts"),
            label=f"{label}.maximum_attempts",
            minimum=1,
            maximum=MAX_LLM_RETRY_POLICY_MAXIMUM_ATTEMPTS,
        )
        initial_interval_seconds = _optional_bounded_int(
            value.get("initial_interval_seconds"),
            label=f"{label}.initial_interval_seconds",
            minimum=1,
            maximum=MAX_LLM_RETRY_POLICY_INTERVAL_SECONDS,
        )
        backoff_coefficient = _optional_bounded_float(
            value.get("backoff_coefficient"),
            label=f"{label}.backoff_coefficient",
            minimum=1.0,
            maximum=MAX_LLM_RETRY_POLICY_BACKOFF_COEFFICIENT,
        )
        maximum_interval_seconds = _optional_bounded_int(
            value.get("maximum_interval_seconds"),
            label=f"{label}.maximum_interval_seconds",
            minimum=1,
            maximum=MAX_LLM_RETRY_POLICY_INTERVAL_SECONDS,
        )
        policy = cls(
            maximum_attempts=(
                DEFAULT_LLM_RETRY_POLICY_MAXIMUM_ATTEMPTS
                if maximum_attempts is None
                else maximum_attempts
            ),
            initial_interval_seconds=(
                DEFAULT_LLM_RETRY_POLICY_INITIAL_INTERVAL_SECONDS
                if initial_interval_seconds is None
                else initial_interval_seconds
            ),
            backoff_coefficient=(
                DEFAULT_LLM_RETRY_POLICY_BACKOFF_COEFFICIENT
                if backoff_coefficient is None
                else backoff_coefficient
            ),
            maximum_interval_seconds=(
                DEFAULT_LLM_RETRY_POLICY_MAXIMUM_INTERVAL_SECONDS
                if maximum_interval_seconds is None
                else maximum_interval_seconds
            ),
        )
        if policy.maximum_interval_seconds < policy.initial_interval_seconds:
            raise ValueError(
                f"Manifest {label}.maximum_interval_seconds must be greater "
                f"than or equal to {label}.initial_interval_seconds."
            )
        return policy

    def to_dict(self) -> dict[str, int | float]:
        return {
            "maximum_attempts": self.maximum_attempts,
            "initial_interval_seconds": self.initial_interval_seconds,
            "backoff_coefficient": self.backoff_coefficient,
            "maximum_interval_seconds": self.maximum_interval_seconds,
        }


ManifestLlmRetryPolicy = ManifestRetryPolicy
_LLM_ID_PATTERN = re.compile(r"^[A-Za-z0-9_.-]+$")
_LEGACY_LLM_OPTION_ID = "default"


@dataclass(frozen=True, slots=True)
class ManifestLlmOption:
    """One selectable LLM configuration in a bundle manifest."""

    id: str
    model: str
    provider: str | None = None
    base_url: str | None = None
    api_key_secret: str | None = None
    retry_policy: ManifestRetryPolicy = field(
        default_factory=ManifestRetryPolicy.default
    )

    @classmethod
    def from_object(
        cls, value: Any, *, option_id: str, label: str
    ) -> ManifestLlmOption:
        if not isinstance(value, Mapping):
            raise ValueError(f"Manifest {label} must be a mapping.")
        _reject_unknown_keys(value, LLM_OPTION_FIELDS, context=label)
        normalized_id = _normalize_llm_id(option_id, label=f"{label} id")
        provider = _optional_non_empty_string(
            value.get("provider"), label=f"{label}.provider"
        )
        if provider is not None:
            provider = provider.lower()
            if provider not in SUPPORTED_LLM_PROVIDERS:
                raise ValueError(
                    f"Manifest {label}.provider must be one of "
                    + ", ".join(repr(item) for item in SUPPORTED_LLM_PROVIDERS)
                    + "."
                )
        base_url = _optional_non_empty_string(
            value.get("base_url"), label=f"{label}.base_url"
        )
        api_key_secret = _optional_environment_variable_name(
            value.get("api_key_secret"),
            label=f"{label}.api_key_secret",
        )
        return cls(
            id=normalized_id,
            provider=provider,
            model=_require_non_empty_string(value.get("model"), label=f"{label}.model"),
            base_url=base_url,
            api_key_secret=api_key_secret,
            retry_policy=ManifestRetryPolicy.from_object(
                value.get("retry_policy"), label=f"{label}.retry_policy"
            ),
        )

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": self.model,
            "retry_policy": self.retry_policy.to_dict(),
        }
        if self.provider is not None:
            payload["provider"] = self.provider
        if self.base_url is not None:
            payload["base_url"] = self.base_url
        if self.api_key_secret is not None:
            payload["api_key_secret"] = self.api_key_secret
        return payload


@dataclass(frozen=True, slots=True)
class ManifestLlm:
    """Selectable LLM settings for one managed bundle."""

    default: str
    options: dict[str, ManifestLlmOption]

    @classmethod
    def from_object(cls, value: Any) -> ManifestLlm | None:
        if value is None:
            return None
        if not isinstance(value, Mapping):
            raise ValueError("Manifest llm must be a mapping.")
        _reject_unknown_keys(value, LLM_FIELDS, context="llm")
        if "options" in value or "default" in value:
            return cls._from_options_object(value)
        option = ManifestLlmOption.from_object(
            value,
            option_id=_LEGACY_LLM_OPTION_ID,
            label="llm",
        )
        return cls(default=option.id, options={option.id: option})

    @classmethod
    def _from_options_object(cls, value: Mapping[str, Any]) -> ManifestLlm:
        raw_options = value.get("options")
        if not isinstance(raw_options, Mapping) or not raw_options:
            raise ValueError("Manifest llm.options must be a non-empty mapping.")
        disallowed_top_level = set(value).intersection(LLM_OPTION_FIELDS)
        if disallowed_top_level:
            raise ValueError(
                "Manifest llm must not mix top-level model/provider fields with llm.options."
            )
        options: dict[str, ManifestLlmOption] = {}
        for raw_id, raw_option in raw_options.items():
            option_id = _normalize_llm_id(raw_id, label="llm.options key")
            if option_id in options:
                raise ValueError(
                    f"Manifest llm.options contains duplicate id {option_id!r}."
                )
            options[option_id] = ManifestLlmOption.from_object(
                raw_option,
                option_id=option_id,
                label=f"llm.options.{option_id}",
            )
        default = _normalize_llm_id(value.get("default"), label="llm.default")
        if default not in options:
            raise ValueError(
                "Manifest llm.default must reference a key in llm.options."
            )
        return cls(default=default, options=options)

    @property
    def default_option(self) -> ManifestLlmOption:
        return self.options[self.default]

    @property
    def model(self) -> str:
        return self.default_option.model

    @property
    def provider(self) -> str | None:
        return self.default_option.provider

    @property
    def base_url(self) -> str | None:
        return self.default_option.base_url

    @property
    def api_key_secret(self) -> str | None:
        return self.default_option.api_key_secret

    @property
    def retry_policy(self) -> ManifestRetryPolicy:
        return self.default_option.retry_policy

    def resolve_option(self, llm_id: str | None) -> ManifestLlmOption:
        option_id = (
            self.default
            if llm_id is None
            else _normalize_llm_id(llm_id, label="llm_id")
        )
        try:
            return self.options[option_id]
        except KeyError as exc:
            raise ValueError(f"Unknown llm_id {option_id!r}.") from exc

    def to_dict(self) -> dict[str, Any]:
        if (
            set(self.options) == {_LEGACY_LLM_OPTION_ID}
            and self.default == _LEGACY_LLM_OPTION_ID
        ):
            return self.default_option.to_dict()
        return {
            "default": self.default,
            "options": {
                option_id: option.to_dict()
                for option_id, option in self.options.items()
            },
        }


def _normalize_llm_id(value: Any, *, label: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"Manifest {label} must be a non-empty string.")
    normalized = value.strip()
    if not normalized:
        raise ValueError(f"Manifest {label} must be a non-empty string.")
    if not _LLM_ID_PATTERN.fullmatch(normalized):
        raise ValueError(
            f"Manifest {label} must contain only letters, numbers, '.', '_', or '-'."
        )
    return normalized


@dataclass(frozen=True, slots=True)
class ManifestSandboxResources:
    """Optional per-sandbox resource limits applied at template build."""

    cpu: int | None = None
    memory_mb: int | None = None

    @classmethod
    def from_object(cls, value: Any) -> ManifestSandboxResources | None:
        if value is None:
            return None
        if not isinstance(value, Mapping):
            raise ValueError("Manifest sandbox.resources must be a mapping.")
        _reject_unknown_keys(
            value, SANDBOX_RESOURCES_FIELDS, context="sandbox.resources"
        )
        cpu = _optional_positive_int(value.get("cpu"), label="sandbox.resources.cpu")
        memory_mb = _optional_positive_int(
            value.get("memory_mb"),
            label="sandbox.resources.memory_mb",
        )
        if cpu is None and memory_mb is None:
            return None
        return cls(cpu=cpu, memory_mb=memory_mb)

    def to_dict(self) -> dict[str, int]:
        payload: dict[str, int] = {}
        if self.cpu is not None:
            payload["cpu"] = self.cpu
        if self.memory_mb is not None:
            payload["memory_mb"] = self.memory_mb
        return payload


@dataclass(frozen=True, slots=True)
class ManifestSandboxRuntimes:
    """Language runtimes requested for the managed sandbox."""

    node: str | None = None
    python: str | None = None
    go: str | None = None

    @classmethod
    def from_object(cls, value: Any) -> ManifestSandboxRuntimes | None:
        if value is None:
            return None
        if not isinstance(value, Mapping):
            raise ValueError("Manifest sandbox.runtimes must be a mapping.")
        _reject_unknown_keys(value, SANDBOX_RUNTIMES_FIELDS, context="sandbox.runtimes")
        node = _optional_non_empty_string(
            value.get("node"), label="sandbox.runtimes.node"
        )
        python = _optional_non_empty_string(
            value.get("python"), label="sandbox.runtimes.python"
        )
        go = _optional_non_empty_string(value.get("go"), label="sandbox.runtimes.go")
        if node is None and python is None and go is None:
            return None
        return cls(node=node, python=python, go=go)

    def to_dict(self) -> dict[str, str]:
        payload: dict[str, str] = {}
        if self.node is not None:
            payload["node"] = self.node
        if self.python is not None:
            payload["python"] = self.python
        if self.go is not None:
            payload["go"] = self.go
        return payload


@dataclass(frozen=True, slots=True)
class ManifestSandboxPackages:
    """System packages requested for the managed sandbox."""

    apt: tuple[str, ...] = ()

    @classmethod
    def from_object(cls, value: Any) -> ManifestSandboxPackages | None:
        if value is None:
            return None
        if not isinstance(value, Mapping):
            raise ValueError("Manifest sandbox.packages must be a mapping.")
        _reject_unknown_keys(value, SANDBOX_PACKAGES_FIELDS, context="sandbox.packages")
        apt = _string_list(value.get("apt"), label="sandbox.packages.apt")
        if not apt:
            return None
        return cls(apt=tuple(apt))

    def to_dict(self) -> dict[str, list[str]]:
        return {"apt": list(self.apt)} if self.apt else {}


@dataclass(frozen=True, slots=True)
class ManifestSandboxSetup:
    """Repo script to run while preparing the managed sandbox."""

    script: str

    @classmethod
    def from_object(cls, value: Any) -> ManifestSandboxSetup | None:
        if value is None:
            return None
        if not isinstance(value, Mapping):
            raise ValueError("Manifest sandbox.setup must be a mapping.")
        _reject_unknown_keys(value, SANDBOX_SETUP_FIELDS, context="sandbox.setup")
        script = _normalize_relative_path(
            _require_non_empty_string(
                value.get("script"), label="sandbox.setup.script"
            ),
            label="sandbox.setup.script",
        )
        return cls(script=script)

    def to_dict(self) -> dict[str, str]:
        return {"script": self.script}


def _string_list(value: Any, *, label: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        raise ValueError(f"Manifest {label} must be a list.")
    parsed = []
    for index, item in enumerate(value):
        parsed.append(_require_non_empty_string(item, label=f"{label}[{index}]"))
    return tuple(parsed)


@dataclass(frozen=True, slots=True)
class ManifestSandbox:
    """Sandbox provider, image, env/secret bindings, and resource limits."""

    provider: ExecutionBackendProvider
    provider_api_key_secret: str | None = None
    dockerfile: str | None = None
    env: dict[str, str] = field(default_factory=dict)
    secrets: tuple[str, ...] = ()
    resources: ManifestSandboxResources | None = None
    runtimes: ManifestSandboxRuntimes | None = None
    packages: ManifestSandboxPackages | None = None
    setup: ManifestSandboxSetup | None = None
    internet_access: bool = False
    storage_mount_path: Literal["/workspace"] | None = None
    storage_binding: str | None = None

    @classmethod
    def from_object(cls, value: Any) -> ManifestSandbox | None:
        if value is None:
            return None
        if not isinstance(value, Mapping):
            raise ValueError("Manifest sandbox must be a mapping.")
        _reject_unknown_keys(value, SANDBOX_FIELDS, context="sandbox")
        provider_raw = _optional_non_empty_string(
            value.get("provider"),
            label="sandbox.provider",
        )
        try:
            provider = (
                ExecutionBackendProvider.E2B
                if provider_raw is None
                else ExecutionBackendProvider(provider_raw)
            )
        except ValueError as exc:
            raise ValueError(
                "Manifest sandbox.provider must be one of "
                + ", ".join(repr(item.value) for item in ExecutionBackendProvider)
                + "."
            ) from exc
        provider_api_key_secret = _optional_environment_variable_name(
            value.get("provider_api_key_secret"),
            label="sandbox.provider_api_key_secret",
        )
        dockerfile = _parse_sandbox_dockerfile(value.get("dockerfile"))
        env = _parse_sandbox_env(value.get("env"))
        secrets = _parse_sandbox_secrets(value.get("secrets"))
        resources = ManifestSandboxResources.from_object(value.get("resources"))
        runtimes = ManifestSandboxRuntimes.from_object(value.get("runtimes"))
        packages = ManifestSandboxPackages.from_object(value.get("packages"))
        setup = ManifestSandboxSetup.from_object(value.get("setup"))
        internet_access = _optional_bool(
            value.get("internet_access"), label="sandbox.internet_access"
        )
        storage_mount_path = _optional_non_empty_string(
            value.get("storage_mount_path"), label="sandbox.storage_mount_path"
        )
        if storage_mount_path is not None and storage_mount_path != "/workspace":
            raise ValueError(
                "Manifest sandbox.storage_mount_path must be '/workspace'."
            )
        storage_binding = _optional_non_empty_string(
            value.get("storage_binding"), label="sandbox.storage_binding"
        )
        if storage_binding is not None:
            storage_binding = normalize_storage_binding_name(
                storage_binding, label="sandbox.storage_binding"
            )
        if dockerfile is not None and (
            runtimes is not None or packages is not None or setup is not None
        ):
            raise ValueError(
                "Manifest sandbox.dockerfile cannot be combined with sandbox.runtimes, sandbox.packages, or sandbox.setup."
            )
        return cls(
            provider=provider,
            provider_api_key_secret=provider_api_key_secret,
            dockerfile=dockerfile,
            env=env,
            secrets=secrets,
            resources=resources,
            runtimes=runtimes,
            packages=packages,
            setup=setup,
            internet_access=False if internet_access is None else internet_access,
            storage_mount_path=storage_mount_path,  # type: ignore[arg-type]
            storage_binding=storage_binding,
        )

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"provider": self.provider.value}
        if self.provider_api_key_secret is not None:
            payload["provider_api_key_secret"] = self.provider_api_key_secret
        if self.dockerfile is not None:
            payload["dockerfile"] = self.dockerfile
        if self.env:
            payload["env"] = dict(self.env)
        if self.secrets:
            payload["secrets"] = list(self.secrets)
        if self.resources is not None:
            payload["resources"] = self.resources.to_dict()
        if self.runtimes is not None:
            payload["runtimes"] = self.runtimes.to_dict()
        if self.packages is not None:
            payload["packages"] = self.packages.to_dict()
        if self.setup is not None:
            payload["setup"] = self.setup.to_dict()
        if self.internet_access:
            payload["internet_access"] = self.internet_access
        if self.storage_mount_path is not None:
            payload["storage_mount_path"] = self.storage_mount_path
        if self.storage_binding is not None:
            payload["storage_binding"] = self.storage_binding
        return payload


@dataclass(frozen=True, slots=True)
class BuiltInTool:
    """One built-in/default tool exposed to the runtime."""

    name: str
    execution_mode: Literal["main"]

    @classmethod
    def from_object(cls, value: Any, *, label: str) -> BuiltInTool:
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
    input_schema: str | None = None
    input_schema_json: dict[str, Any] | None = None
    runtime: Literal["typescript", "python"] | None = None
    handler: str | None = None
    execution_mode: Literal["external", "main"] = "external"
    output_schema: str | None = None
    output_schema_json: dict[str, Any] | None = None
    retries: int | None = None
    retry_policy: ManifestRetryPolicy | None = None
    timeout_seconds: int | None = None

    @classmethod
    def from_object(cls, value: Any, *, label: str) -> CustomTool:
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
        input_schema = None
        input_schema_json = None
        if value.get("input_schema_json") is not None:
            input_schema_json = _parse_json_schema_object(
                value.get("input_schema_json"), label=f"{label}.input_schema_json"
            )
        if value.get("input_schema") is not None:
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
        if input_schema is None and input_schema_json is None:
            raise ValueError(
                f"Manifest {label} must set input_schema or input_schema_json."
            )
        if input_schema is not None and input_schema_json is not None:
            raise ValueError(
                f"Manifest {label} must not set both input_schema and input_schema_json."
            )
        raw_output_schema = value.get("output_schema")
        output_schema = None
        output_schema_json = None
        if value.get("output_schema_json") is not None:
            output_schema_json = _parse_json_schema_object(
                value.get("output_schema_json"), label=f"{label}.output_schema_json"
            )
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
        if output_schema is not None and output_schema_json is not None:
            raise ValueError(
                f"Manifest {label} must not set both output_schema and output_schema_json."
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

        runtime: str | None = None
        handler: str | None = None
        if execution_mode == "main":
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
        else:
            if value.get("runtime") is not None:
                raise ValueError(
                    f"Manifest {label}.runtime is not allowed for external tools."
                )
            if value.get("handler") is not None:
                raise ValueError(
                    f"Manifest {label}.handler is not allowed for external tools."
                )

        retries, retry_policy = _parse_custom_tool_retry_config(
            value,
            label=label,
            execution_mode=execution_mode,
        )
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
            input_schema_json=input_schema_json,
            output_schema=output_schema,
            output_schema_json=output_schema_json,
            runtime=runtime,  # type: ignore[arg-type]
            handler=handler,
            execution_mode=execution_mode,  # type: ignore[arg-type]
            retries=retries,
            retry_policy=retry_policy,
            timeout_seconds=timeout_seconds,
        )

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "name": self.name,
            "source_name": self.source_name,
            "source_path": self.source_path,
            "description": self.description,
            "execution_mode": self.execution_mode,
        }
        if self.input_schema is not None:
            payload["input_schema"] = self.input_schema
        if self.input_schema_json is not None:
            payload["input_schema_json"] = self.input_schema_json
        if self.runtime is not None:
            payload["runtime"] = self.runtime
        if self.handler is not None:
            payload["handler"] = self.handler
        if self.output_schema is not None:
            payload["output_schema"] = self.output_schema
        if self.output_schema_json is not None:
            payload["output_schema_json"] = self.output_schema_json
        if self.retries is not None:
            payload["retries"] = self.retries
        if self.retry_policy is not None:
            payload["retry_policy"] = self.retry_policy.to_dict()
        if self.timeout_seconds is not None:
            payload["timeout_seconds"] = self.timeout_seconds
        return payload


def _parse_custom_tool_retry_config(
    value: Mapping[str, Any],
    *,
    label: str,
    execution_mode: str,
) -> tuple[int | None, ManifestRetryPolicy | None]:
    raw_retries = value.get("retries")
    raw_retry_policy = value.get("retry_policy")
    if execution_mode != "main":
        if raw_retries is not None:
            raise ValueError(
                f"Manifest {label}.retries is not allowed for external tools."
            )
        if raw_retry_policy is not None:
            raise ValueError(
                f"Manifest {label}.retry_policy is not allowed for external tools."
            )
        return None, None

    if raw_retries is not None and raw_retry_policy is not None:
        raise ValueError(
            f"Manifest {label} must not set both retries and retry_policy."
        )
    retries = _optional_positive_int(raw_retries, label=f"{label}.retries")
    retry_policy = (
        ManifestRetryPolicy.from_object(
            raw_retry_policy,
            label=f"{label}.retry_policy",
        )
        if raw_retry_policy is not None
        else None
    )
    return retries, retry_policy


@dataclass(frozen=True, slots=True)
class BundleSkill:
    """One normalized bundle skill bundled with a managed version."""

    name: str
    source_path: str
    skill_file: str
    description: str
    disable_model_invocation: bool | None = None

    @classmethod
    def from_object(cls, value: Any, *, label: str) -> BundleSkill:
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
class BundleExtension:
    """One normalized extension bundled with a version."""

    name: str
    source_path: str

    @classmethod
    def from_object(cls, value: Any, *, label: str) -> BundleExtension:
        if not isinstance(value, Mapping):
            raise ValueError(f"Manifest {label} must be an object.")
        _reject_unknown_keys(value, EXTENSION_FIELDS, context=label)
        name = _require_non_empty_string(value.get("name"), label=f"{label}.name")
        source_path = _normalize_relative_path(
            _require_non_empty_string(
                value.get("source_path"),
                label=f"{label}.source_path",
            ),
            label=f"{label}.source_path",
        )
        expected_path = PurePosixPath("extensions") / name
        if PurePosixPath(source_path) != expected_path:
            raise ValueError(f"Manifest {label}.source_path must be extensions/{name}.")
        return cls(name=name, source_path=source_path)

    def to_dict(self) -> dict[str, str]:
        return {"name": self.name, "source_path": self.source_path}


@dataclass(frozen=True, slots=True)
class ManifestHarnessCustomRuntimeServer:
    """Sandbox-local runtime HTTP server entrypoint."""

    command: str
    port: int
    health_path: str
    advance_path: str

    @classmethod
    def from_object(
        cls, value: Any, *, label: str
    ) -> ManifestHarnessCustomRuntimeServer:
        if not isinstance(value, Mapping):
            raise ValueError(f"Manifest {label} must be an object.")
        _reject_unknown_keys(value, CUSTOM_RUNTIME_SERVER_FIELDS, context=label)
        command = _require_non_empty_string(
            value.get("command"),
            label=f"{label}.command",
        )
        port = _optional_positive_int(value.get("port"), label=f"{label}.port")
        if port is None:
            raise ValueError(f"Manifest {label}.port is required.")
        return cls(
            command=command,
            port=port,
            health_path=_require_absolute_route_path(
                value.get("health_path"),
                label=f"{label}.health_path",
            ),
            advance_path=_require_absolute_route_path(
                value.get("advance_path"),
                label=f"{label}.advance_path",
            ),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "command": self.command,
            "port": self.port,
            "health_path": self.health_path,
            "advance_path": self.advance_path,
        }

    def to_runtime_config(self) -> RuntimeCustomServerConfig:
        return RuntimeCustomServerConfig(
            command=self.command,
            port=self.port,
            health_path=self.health_path,
            advance_path=self.advance_path,
        )


@dataclass(frozen=True, slots=True)
class ManifestHarnessFlue:
    """First-class Flue project entrypoint."""

    agent: str | None = None
    build_command: str | None = None

    @classmethod
    def from_object(cls, value: Any, *, label: str) -> ManifestHarnessFlue:
        if value is None:
            return cls()
        if not isinstance(value, Mapping):
            raise ValueError(f"Manifest {label} must be an object.")
        _reject_unknown_keys(value, FLUE_HARNESS_FIELDS, context=label)
        return cls(
            agent=_optional_non_empty_string(
                value.get("agent"), label=f"{label}.agent"
            ),
            build_command=_optional_non_empty_string(
                value.get("build_command"), label=f"{label}.build_command"
            ),
        )

    def to_dict(self) -> dict[str, str]:
        payload: dict[str, str] = {}
        if self.agent is not None:
            payload["agent"] = self.agent
        if self.build_command is not None:
            payload["build_command"] = self.build_command
        return payload


@dataclass(frozen=True, slots=True)
class ManifestHarness:
    """Runtime harness configuration for the sandbox-local Dari runtime protocol."""

    kind: str
    protocol: str
    custom_runtime_server: ManifestHarnessCustomRuntimeServer | None = None
    flue: ManifestHarnessFlue | None = None

    @classmethod
    def from_object(cls, value: Any) -> ManifestHarness:
        if value == "flue":
            return cls(kind="flue", protocol=SUPPORTED_HARNESS_PROTOCOLS[0])
        if isinstance(value, str):
            raise ValueError("Manifest harness string shorthand only supports 'flue'.")
        if not isinstance(value, Mapping):
            raise ValueError("Manifest harness must be an object.")
        _reject_unknown_keys(value, HARNESS_FIELDS, context="harness")
        kind = _require_non_empty_string(value.get("kind"), label="harness.kind")
        try:
            require_harness_definition(kind)
        except ValueError as exc:
            raise ValueError("Manifest " + str(exc)) from exc
        protocol = (
            _optional_non_empty_string(
                value.get("protocol"),
                label="harness.protocol",
            )
            or SUPPORTED_HARNESS_PROTOCOLS[0]
        )
        if protocol not in SUPPORTED_HARNESS_PROTOCOLS:
            raise ValueError(
                "Manifest harness.protocol must be one of "
                + ", ".join(repr(item) for item in SUPPORTED_HARNESS_PROTOCOLS)
                + "."
            )
        custom_runtime_server = None
        flue = ManifestHarnessFlue.from_object(value.get("flue"), label="harness.flue")
        return cls(
            kind=kind,
            protocol=protocol,
            custom_runtime_server=custom_runtime_server,
            flue=flue,
        )

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "kind": self.kind,
            "protocol": self.protocol,
        }
        if self.custom_runtime_server is not None:
            definition = require_harness_definition(self.kind)
            runtime_server_field = definition.runtime_server_field
            if runtime_server_field is None:
                raise ValueError(
                    f"Manifest harness.{self.kind} does not support a runtime server."
                )
            payload[runtime_server_field] = self.custom_runtime_server.to_dict()
        elif self.kind == "flue" and self.flue is not None:
            flue_payload = self.flue.to_dict()
            if flue_payload:
                payload["flue"] = flue_payload
        return payload


@dataclass(frozen=True, slots=True)
class AgentManifest:
    """Typed manifest shape used after transport parsing."""

    name: str | None = None
    harness: ManifestHarness | None = None
    instructions: BundleInstructions | None = None
    sandbox: ManifestSandbox | None = None
    llm: ManifestLlm | None = None
    model_backend: AgentModelBackend | None = None
    built_in_tools: tuple[BuiltInTool, ...] = ()
    custom_tools: tuple[CustomTool, ...] = ()
    skills: tuple[BundleSkill, ...] = ()
    extensions: tuple[BundleExtension, ...] = ()

    @classmethod
    def from_object(cls, value: Any) -> AgentManifest:
        if not isinstance(value, Mapping):
            raise ValueError("Manifest must be a mapping.")
        return cls.from_mapping(value)

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> AgentManifest:
        _reject_unknown_keys(value, ROOT_FIELDS, context="manifest")
        name = _require_non_empty_string(value.get("name"), label="name")
        harness = ManifestHarness.from_object(value.get("harness"))
        harness_definition = require_harness_definition(harness.kind)
        instructions_value = value.get("instructions")
        instructions = (
            None
            if instructions_value is None
            else BundleInstructions.from_object(instructions_value)
        )
        if instructions is None and harness.kind != "flue":
            raise ValueError("Manifest instructions block is required.")
        sandbox = ManifestSandbox.from_object(value.get("sandbox"))
        llm = ManifestLlm.from_object(value.get("llm"))
        model_backend = manifest_model_backend_from_object(value.get("model_backend"))
        router_backed = model_backend is not None and model_backend.kind == "router"
        if llm is None and harness_definition.requires_llm and not router_backed:
            raise ValueError("Manifest llm block is required.")

        built_in_tools = _parse_built_in_tools(
            value.get("built_in_tools"), required=harness.kind != "flue"
        )
        custom_tools = _parse_custom_tools(
            value.get("custom_tools"), required=harness.kind != "flue"
        )
        skills = _parse_skills(value.get("skills"))
        extensions = _parse_extensions(value.get("extensions"))
        _reject_duplicate_tool_names(built_in_tools, custom_tools)
        _reject_duplicate_custom_tool_paths(custom_tools)
        _reject_duplicate_skill_names(skills)
        _reject_duplicate_skill_paths(skills)
        _reject_duplicate_extension_names(extensions)
        _reject_duplicate_extension_paths(extensions)

        return cls(
            name=name,
            harness=harness,
            instructions=instructions,
            sandbox=sandbox,
            llm=llm,
            model_backend=model_backend,
            built_in_tools=built_in_tools,
            custom_tools=custom_tools,
            skills=skills,
            extensions=extensions,
        )

    @classmethod
    def from_stored_object(cls, value: Any) -> AgentManifest:
        if not isinstance(value, Mapping):
            raise ValueError("Manifest must be a mapping.")
        mapping = {
            str(key): item for key, item in value.items() if isinstance(key, str)
        }
        return cls.from_mapping(mapping)

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "name": self.name,
            "harness": None if self.harness is None else self.harness.to_dict(),
            "instructions": (
                None if self.instructions is None else self.instructions.to_dict()
            ),
            "built_in_tools": [tool.to_dict() for tool in self.built_in_tools],
            "custom_tools": [tool.to_dict() for tool in self.custom_tools],
            "skills": [skill.to_dict() for skill in self.skills],
        }
        if self.extensions:
            payload["extensions"] = [
                extension.to_dict() for extension in self.extensions
            ]
        if self.sandbox is not None:
            payload["sandbox"] = self.sandbox.to_dict()
        if self.llm is not None:
            payload["llm"] = self.llm.to_dict()
        if self.model_backend is not None:
            payload["model_backend"] = model_backend_to_dict(self.model_backend)
        return payload

    def to_public_dict(self) -> dict[str, Any]:
        """Return the public manifest shape for API inspection responses."""
        if self.harness is None or self.harness.kind != "flue":
            return self.to_dict()

        payload: dict[str, Any] = {"name": self.name}
        if self.harness.flue is not None:
            flue_payload = self.harness.flue.to_dict()
            if flue_payload:
                payload["flue"] = flue_payload
        if self.sandbox is not None:
            sandbox_payload: dict[str, Any] = {}
            if self.sandbox.env:
                sandbox_payload["env"] = dict(self.sandbox.env)
            if self.sandbox.secrets:
                sandbox_payload["secrets"] = list(self.sandbox.secrets)
            if sandbox_payload:
                payload["sandbox"] = sandbox_payload
        return payload


def _require_absolute_route_path(value: Any, *, label: str) -> str:
    path = _require_non_empty_string(value, label=label)
    if not path.startswith("/"):
        raise ValueError(f"Manifest {label} must start with '/'.")
    if any(character.isspace() for character in path):
        raise ValueError(f"Manifest {label} must not contain whitespace.")
    return path


def _parse_built_in_tools(
    value: Any, *, required: bool = True
) -> tuple[BuiltInTool, ...]:
    if value is None:
        if not required:
            return ()
        raise ValueError("Manifest built_in_tools is required.")
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes, bytearray)):
        raise ValueError("Manifest built_in_tools must be a list.")
    return tuple(
        BuiltInTool.from_object(item, label=f"built_in_tools[{index}]")
        for index, item in enumerate(value)
    )


def _parse_custom_tools(value: Any, *, required: bool = True) -> tuple[CustomTool, ...]:
    if value is None:
        if not required:
            return ()
        raise ValueError("Manifest custom_tools is required.")
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes, bytearray)):
        raise ValueError("Manifest custom_tools must be a list.")
    return tuple(
        CustomTool.from_object(item, label=f"custom_tools[{index}]")
        for index, item in enumerate(value)
    )


def _parse_skills(value: Any) -> tuple[BundleSkill, ...]:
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
    built_in_names = set(SUPPORTED_BUILT_IN_TOOL_NAMES)
    seen: set[str] = set()
    for tool in [*built_in_tools, *custom_tools]:
        if isinstance(tool, CustomTool) and tool.name in built_in_names:
            raise ValueError(
                f"Manifest custom tool name {tool.name!r} is reserved for a built-in tool."
            )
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


def _parse_extensions(value: Any) -> tuple[BundleExtension, ...]:
    if value is None:
        return ()
    if not isinstance(value, list):
        raise ValueError("Manifest extensions must be a list.")
    return tuple(
        BundleExtension.from_object(item, label=f"extensions[{index}]")
        for index, item in enumerate(value)
    )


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


def _reject_duplicate_extension_names(extensions: Sequence[BundleExtension]) -> None:
    seen: set[str] = set()
    for extension in extensions:
        if extension.name in seen:
            raise ValueError(
                f"Manifest declares duplicate extension name {extension.name!r}."
            )
        seen.add(extension.name)


def _reject_duplicate_extension_paths(extensions: Sequence[BundleExtension]) -> None:
    seen: set[str] = set()
    for extension in extensions:
        if extension.source_path in seen:
            raise ValueError(
                "Manifest declares duplicate extension source_path "
                f"{extension.source_path!r}."
            )
        seen.add(extension.source_path)


def _parse_json_schema_object(value: Any, *, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(f"Manifest {label} must be a JSON Schema object.")
    validation_error = check_json_schema(value, label=f"Manifest {label}")
    if validation_error is not None:
        raise ValueError(validation_error)
    return value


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
    if candidate == source_prefix and not source_prefix.suffix:
        raise ValueError(
            f"Manifest {label} must point to a file inside {source_path!r}."
        )


def _normalize_handler_reference(
    value: Any,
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
