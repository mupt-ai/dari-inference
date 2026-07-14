"""Application value objects for custom router configuration."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from agent_host.contracts import (
    REASONING_EFFORT_VALUES,
    ROUTER_CUSTOM_RULE_WHEN_MAX_LENGTH,
    ROUTER_CUSTOM_RULES_MAX_COUNT,
)

_CUSTOM_CONFIG_FIELDS = frozenset({"rules", "default", "default_thinking_level"})
_CUSTOM_RULE_FIELDS = frozenset({"when", "use", "thinking_level"})


@dataclass(frozen=True, slots=True)
class CustomRouterRule:
    when: str
    use: str
    thinking_level: str | None

    def to_json(self) -> dict[str, object]:
        return {
            "when": self.when,
            "use": self.use,
            "thinking_level": self.thinking_level,
        }


@dataclass(frozen=True, slots=True)
class CustomRouterConfig:
    rules: tuple[CustomRouterRule, ...]
    default: str | None = None
    default_thinking_level: str | None = None

    @classmethod
    def normalize(
        cls,
        config: Mapping[str, object],
        model_thinking_levels: Mapping[str, list[str]],
    ) -> CustomRouterConfig:
        parsed = cls._parse(config, ignore_unknown_top_level=False)
        return parsed.require_enabled_model_thinking_levels(model_thinking_levels)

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
        default, default_thinking_level = _parse_default(
            config.get("default"),
            config.get("default_thinking_level"),
        )
        return cls(
            rules=parsed_rules,
            default=default,
            default_thinking_level=default_thinking_level,
        )

    def require_enabled_model_thinking_levels(
        self, model_thinking_levels: Mapping[str, list[str]]
    ) -> CustomRouterConfig:
        for index, rule in enumerate(self.rules):
            _require_enabled_target(
                model=rule.use,
                thinking_level=rule.thinking_level,
                model_thinking_levels=model_thinking_levels,
                label=f"custom_config.rules[{index}]",
            )
        if self.default is not None:
            _require_enabled_target(
                model=self.default,
                thinking_level=self.default_thinking_level,
                model_thinking_levels=model_thinking_levels,
                label="custom_config.default",
            )
        return self

    def without_model(self, model_id: str) -> CustomRouterConfig | None:
        remaining_rules = tuple(rule for rule in self.rules if rule.use != model_id)
        if len(remaining_rules) == len(self.rules) and self.default != model_id:
            return self
        if not remaining_rules:
            return None
        removing_default = self.default == model_id
        return CustomRouterConfig(
            rules=remaining_rules,
            default=None if removing_default else self.default,
            default_thinking_level=(
                None if removing_default else self.default_thinking_level
            ),
        )

    def to_json(self) -> dict[str, object]:
        return {
            "rules": [rule.to_json() for rule in self.rules],
            "default": self.default,
            "default_thinking_level": self.default_thinking_level,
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
    thinking_level = _parse_thinking_level(
        rule.get("thinking_level"),
        label=f"custom_config.rules[{index}].thinking_level",
    )
    return CustomRouterRule(
        when=normalized_when,
        use=model,
        thinking_level=thinking_level,
    )


def _parse_default(
    default: object,
    default_thinking_level: object,
) -> tuple[str | None, str | None]:
    if default is None and default_thinking_level is None:
        return None, None
    normalized = default.strip() if isinstance(default, str) else ""
    if not normalized:
        raise ValueError("custom_config.default must be a non-empty string.")
    thinking_level = _parse_thinking_level(
        default_thinking_level,
        label="custom_config.default_thinking_level",
    )
    return normalized, thinking_level


def _parse_thinking_level(value: object, *, label: str) -> str | None:
    if value is None:
        return None
    normalized = value.strip().lower() if isinstance(value, str) else ""
    if normalized not in REASONING_EFFORT_VALUES:
        supported = ", ".join(REASONING_EFFORT_VALUES)
        raise ValueError(f"{label} must be null or one of: {supported}.")
    return normalized


def _require_enabled_target(
    *,
    model: str,
    thinking_level: str | None,
    model_thinking_levels: Mapping[str, list[str]],
    label: str,
) -> None:
    enabled_levels = model_thinking_levels.get(model)
    if enabled_levels is None:
        raise ValueError(f"{label} must use one of the router's enabled models.")
    if thinking_level is not None and thinking_level not in enabled_levels:
        raise ValueError(
            f"{label} thinking level {thinking_level!r} must be enabled for model "
            f"{model!r}."
        )


def _sorted_names(values: set[object]) -> str:
    return ", ".join(sorted(str(value) for value in values))
