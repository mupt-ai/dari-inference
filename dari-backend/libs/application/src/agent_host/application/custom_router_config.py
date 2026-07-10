"""Application value objects for custom router configuration."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from agent_host.contracts import (
    ROUTER_CUSTOM_RULE_WHEN_MAX_LENGTH,
    ROUTER_CUSTOM_RULES_MAX_COUNT,
)

_CUSTOM_CONFIG_FIELDS = frozenset({"rules", "default"})
_CUSTOM_RULE_FIELDS = frozenset({"when", "use"})


@dataclass(frozen=True, slots=True)
class CustomRouterRule:
    when: str
    use: str

    def to_json(self) -> dict[str, object]:
        return {"when": self.when, "use": self.use}


@dataclass(frozen=True, slots=True)
class CustomRouterConfig:
    rules: tuple[CustomRouterRule, ...]
    default: str | None = None

    @classmethod
    def normalize(
        cls, config: Mapping[str, object], enabled_models: tuple[str, ...]
    ) -> CustomRouterConfig:
        parsed = cls._parse(config, ignore_unknown_top_level=False)
        return parsed.require_enabled_models(enabled_models)

    @classmethod
    def from_storage(
        cls, config: Mapping[str, Any] | None
    ) -> CustomRouterConfig | None:
        if config is None:
            return None
        return cls._parse(config, ignore_unknown_top_level=True)

    @classmethod
    def _parse(
        cls, config: Mapping[str, object], *, ignore_unknown_top_level: bool
    ) -> CustomRouterConfig:
        if not isinstance(config, Mapping):
            raise ValueError("custom_config must be an object.")
        unknown = set(config) - _CUSTOM_CONFIG_FIELDS
        if unknown and not ignore_unknown_top_level:
            raise ValueError(f"Unknown custom_config fields: {_sorted_names(unknown)}.")
        rules = config.get("rules")
        if not isinstance(rules, list) or not rules:
            raise ValueError("custom_config.rules must be a non-empty array.")
        if len(rules) > ROUTER_CUSTOM_RULES_MAX_COUNT:
            raise ValueError(
                f"custom_config supports at most {ROUTER_CUSTOM_RULES_MAX_COUNT} rules."
            )
        parsed_rules = tuple(
            _parse_rule(rule, index) for index, rule in enumerate(rules)
        )
        default = config.get("default")
        parsed_default = _parse_default(default)
        return cls(rules=parsed_rules, default=parsed_default)

    def require_enabled_models(
        self, enabled_models: tuple[str, ...]
    ) -> CustomRouterConfig:
        allowed = set(enabled_models)
        for index, rule in enumerate(self.rules):
            if rule.use not in allowed:
                raise ValueError(
                    f"custom_config.rules[{index}].use must be one of the router's "
                    "enabled models."
                )
        if self.default is not None and self.default not in allowed:
            raise ValueError(
                "custom_config.default must be one of the router's enabled models."
            )
        return self

    def without_model(self, model_id: str) -> CustomRouterConfig | None:
        remaining_rules = tuple(rule for rule in self.rules if rule.use != model_id)
        if len(remaining_rules) == len(self.rules) and self.default != model_id:
            return self
        if not remaining_rules:
            return None
        return CustomRouterConfig(
            rules=remaining_rules,
            default=None if self.default == model_id else self.default,
        )

    def to_json(self) -> dict[str, object]:
        return {
            "rules": [rule.to_json() for rule in self.rules],
            "default": self.default,
        }


def _parse_rule(rule: object, index: int) -> CustomRouterRule:
    if not isinstance(rule, Mapping):
        raise ValueError(f"custom_config.rules[{index}] must be an object.")
    unknown_rule = set(rule) - _CUSTOM_RULE_FIELDS
    if unknown_rule:
        raise ValueError(
            f"Unknown custom_config.rules[{index}] fields: "
            f"{_sorted_names(unknown_rule)}."
        )
    when = rule.get("when")
    if not isinstance(when, str) or not when.strip():
        raise ValueError(
            f"custom_config.rules[{index}].when must be a non-empty string."
        )
    normalized_when = when.strip()
    if len(normalized_when) > ROUTER_CUSTOM_RULE_WHEN_MAX_LENGTH:
        raise ValueError(
            f"custom_config.rules[{index}].when must be at most "
            f"{ROUTER_CUSTOM_RULE_WHEN_MAX_LENGTH} characters."
        )
    use = rule.get("use")
    model = use.strip() if isinstance(use, str) else ""
    if not model:
        raise ValueError(
            f"custom_config.rules[{index}].use must be a non-empty string."
        )
    return CustomRouterRule(when=normalized_when, use=model)


def _parse_default(default: object) -> str | None:
    if default is None:
        return None
    normalized = default.strip() if isinstance(default, str) else ""
    if not normalized:
        raise ValueError("custom_config.default must be a non-empty string.")
    return normalized


def _sorted_names(values: set[object]) -> str:
    return ", ".join(sorted(str(value) for value in values))
