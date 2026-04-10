"""Typed manifest contracts shared across API, application, and execution."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
import re
from typing import Any

ENVIRONMENT_VARIABLE_NAME_PATTERN = re.compile(r"^[A-Z_][A-Z0-9_]*$")
TOP_LEVEL_FIELDS = {
    "name",
    "sdk",
    "entrypoint",
    "runtime",
    "retries",
    "secrets",
    "env",
}
RUNTIME_FIELDS = {"language", "version", "timeout_seconds"}
RETRIES_FIELDS = {"max_attempts"}


@dataclass(frozen=True, slots=True)
class ManifestRuntime:
    """Optional runtime settings from the manifest."""

    language: str | None = None
    version: str | None = None
    timeout_seconds: int | None = None
    extra_fields: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_object(cls, value: object) -> ManifestRuntime | None:
        """Parse one runtime block from a raw manifest payload."""
        if value is None:
            return None
        if not isinstance(value, Mapping):
            raise ValueError("Manifest runtime must be a mapping.")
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
            extra_fields=_extra_fields(value, known_fields=RUNTIME_FIELDS),
        )

    def to_dict(self) -> dict[str, Any]:
        """Return the runtime payload without dropping preserved extras."""
        payload = dict(self.extra_fields)
        if self.language is not None:
            payload["language"] = self.language
        if self.version is not None:
            payload["version"] = self.version
        if self.timeout_seconds is not None:
            payload["timeout_seconds"] = self.timeout_seconds
        return payload


@dataclass(frozen=True, slots=True)
class RetryPolicy:
    """Optional retry policy settings from the manifest."""

    max_attempts: int | None = None
    extra_fields: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_object(cls, value: object) -> RetryPolicy | None:
        """Parse one retry policy block from a raw manifest payload."""
        if value is None:
            return None
        if not isinstance(value, Mapping):
            raise ValueError("Manifest retries must be a mapping.")
        return cls(
            max_attempts=_optional_positive_int(
                value.get("max_attempts"),
                label="retries.max_attempts",
            ),
            extra_fields=_extra_fields(value, known_fields=RETRIES_FIELDS),
        )

    def to_dict(self) -> dict[str, Any]:
        """Return the retry payload without dropping preserved extras."""
        payload = dict(self.extra_fields)
        if self.max_attempts is not None:
            payload["max_attempts"] = self.max_attempts
        return payload


@dataclass(frozen=True, slots=True)
class AgentManifest:
    """Typed manifest shape used after transport parsing."""

    name: str | None = None
    sdk: str | None = None
    entrypoint: str | None = None
    runtime: ManifestRuntime | None = None
    retries: RetryPolicy | None = None
    secrets: tuple[str, ...] = ()
    env: dict[str, str] = field(default_factory=dict)
    extra_fields: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_object(cls, value: object) -> AgentManifest:
        """Parse one manifest object from a raw payload."""
        if not isinstance(value, Mapping):
            raise ValueError("Manifest must be a mapping.")
        return cls.from_mapping(value)

    @classmethod
    def from_stored_object(cls, value: object) -> AgentManifest:
        """Parse one persisted manifest payload, preserving legacy env keys."""
        if not isinstance(value, Mapping):
            raise ValueError("Manifest must be a mapping.")
        return cls._from_mapping(value, preserve_legacy_env_keys=True)

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> AgentManifest:
        """Parse one manifest mapping into the shared contract."""
        return cls._from_mapping(value, preserve_legacy_env_keys=False)

    @classmethod
    def _from_mapping(
        cls,
        value: Mapping[str, Any],
        *,
        preserve_legacy_env_keys: bool,
    ) -> AgentManifest:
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
            sdk=_optional_manifest_string(value.get("sdk"), label="sdk"),
            entrypoint=_optional_manifest_string(
                value.get("entrypoint"),
                label="entrypoint",
            ),
            runtime=ManifestRuntime.from_object(value.get("runtime")),
            retries=RetryPolicy.from_object(value.get("retries")),
            secrets=secrets,
            env=env,
            extra_fields=_extra_fields(value, known_fields=TOP_LEVEL_FIELDS),
        )

    def to_dict(self) -> dict[str, Any]:
        """Return the manifest as a JSON-serializable payload."""
        payload = dict(self.extra_fields)
        if self.name is not None:
            payload["name"] = self.name
        if self.sdk is not None:
            payload["sdk"] = self.sdk
        if self.entrypoint is not None:
            payload["entrypoint"] = self.entrypoint
        if self.runtime is not None:
            runtime_payload = self.runtime.to_dict()
            if runtime_payload:
                payload["runtime"] = runtime_payload
        if self.retries is not None:
            retry_payload = self.retries.to_dict()
            if retry_payload:
                payload["retries"] = retry_payload
        if self.secrets:
            payload["secrets"] = list(self.secrets)
        if self.env:
            payload["env"] = dict(self.env)
        return payload


def _optional_manifest_string(value: object, *, label: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"Manifest {label} must be a string.")
    stripped = value.strip()
    return stripped or None


def _optional_positive_int(value: object, *, label: str) -> int | None:
    if value is None:
        return None
    if not isinstance(value, int) or value <= 0:
        raise ValueError(f"Manifest {label} must be a positive integer.")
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
            else _normalize_environment_variable_name(raw_name, label="env key")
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
        name = _normalize_environment_variable_name(raw_name, label="secret name")
        if name in seen:
            raise ValueError(f"Manifest declares duplicate secret name {name!r}.")
        seen.add(name)
        resolved.append(name)
    return tuple(resolved)


def _normalize_environment_variable_name(value: object, *, label: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"Manifest {label}s must be strings.")
    normalized = value.strip()
    if not normalized or not ENVIRONMENT_VARIABLE_NAME_PATTERN.fullmatch(normalized):
        raise ValueError(f"Manifest {label} {value!r} must match ^[A-Z_][A-Z0-9_]*$.")
    return normalized


def _extra_fields(
    value: Mapping[str, Any],
    *,
    known_fields: set[str],
) -> dict[str, Any]:
    return {
        key: item
        for key, item in value.items()
        if isinstance(key, str) and key not in known_fields
    }
