"""Runtime definitions shared across manifest and worker layers."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

HarnessFamily = Literal["custom"]


@dataclass(frozen=True, slots=True)
class HarnessDefinition:
    """Static capabilities for one manifest runtime kind."""

    kind: str
    family: HarnessFamily
    requires_llm: bool
    runtime_server_field: str | None = None
    runtime_server_required: bool = False
    default_builtin_tools: bool = False

    @property
    def requires_runtime_server(self) -> bool:
        return self.runtime_server_required

    @property
    def requires_custom_runtime_server(self) -> bool:
        return False

    @property
    def is_managed(self) -> bool:
        return False

    @property
    def is_custom(self) -> bool:
        return True


HARNESS_DEFINITIONS: tuple[HarnessDefinition, ...] = (
    HarnessDefinition(kind="flue", family="custom", requires_llm=False),
)

SUPPORTED_HARNESS_KINDS = tuple(definition.kind for definition in HARNESS_DEFINITIONS)
MANAGED_HARNESS_KINDS: tuple[str, ...] = ()
CUSTOM_HARNESS_KINDS = SUPPORTED_HARNESS_KINDS

_HARNESS_BY_KIND = {definition.kind: definition for definition in HARNESS_DEFINITIONS}


def get_harness_definition(kind: str) -> HarnessDefinition | None:
    """Return the static definition for one manifest runtime kind."""
    return _HARNESS_BY_KIND.get(kind)


def require_harness_definition(kind: str) -> HarnessDefinition:
    definition = get_harness_definition(kind)
    if definition is None:
        supported = ", ".join(repr(item) for item in SUPPORTED_HARNESS_KINDS)
        raise ValueError(f"harness.kind must be one of {supported}.")
    return definition
