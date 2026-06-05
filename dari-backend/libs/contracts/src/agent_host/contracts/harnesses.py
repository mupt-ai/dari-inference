"""Harness definitions shared across manifest and runtime layers."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

HarnessFamily = Literal["managed", "custom"]


@dataclass(frozen=True, slots=True)
class HarnessDefinition:
    """Static capabilities for one manifest harness kind."""

    kind: str
    family: HarnessFamily
    requires_llm: bool
    requires_custom_runtime_server: bool = False

    @property
    def is_managed(self) -> bool:
        return self.family == "managed"

    @property
    def is_custom(self) -> bool:
        return self.family == "custom"


HARNESS_DEFINITIONS: tuple[HarnessDefinition, ...] = (
    HarnessDefinition(
        kind="customRuntimeServer",
        family="custom",
        requires_llm=False,
        requires_custom_runtime_server=True,
    ),
    HarnessDefinition(kind="pi", family="managed", requires_llm=True),
)

SUPPORTED_HARNESS_KINDS = tuple(definition.kind for definition in HARNESS_DEFINITIONS)
MANAGED_HARNESS_KINDS = tuple(
    definition.kind for definition in HARNESS_DEFINITIONS if definition.is_managed
)
CUSTOM_HARNESS_KINDS = tuple(
    definition.kind for definition in HARNESS_DEFINITIONS if definition.is_custom
)

_HARNESS_BY_KIND = {definition.kind: definition for definition in HARNESS_DEFINITIONS}


def get_harness_definition(kind: str) -> HarnessDefinition | None:
    """Return the static definition for one manifest harness kind."""
    return _HARNESS_BY_KIND.get(kind)


def require_harness_definition(kind: str) -> HarnessDefinition:
    definition = get_harness_definition(kind)
    if definition is None:
        supported = ", ".join(repr(item) for item in SUPPORTED_HARNESS_KINDS)
        raise ValueError(f"harness.kind must be one of {supported}.")
    return definition
