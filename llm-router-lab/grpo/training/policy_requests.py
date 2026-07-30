"""Typed request parsing at the GRPO policy server boundary."""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any


@dataclass(frozen=True)
class SampleRequest:
    messages: list[dict[str, Any]]
    actions: list[str]
    seed: int
    lease_turns: list[int]


@dataclass(frozen=True)
class UpdateDecision:
    messages: list[dict[str, Any]]
    actions: list[str]
    lease_turns: list[int]
    completion_token_ids: list[int]
    old_token_logprobs: list[float]
    advantage: float
    weight: float
    thinking_token_count: int
    forced_thinking_suffix_token_count: int


@dataclass(frozen=True)
class UpdateRequest:
    update_id: str
    policy_version: int
    decisions: list[UpdateDecision]


def parse_sample_request(body: dict[str, Any]) -> SampleRequest:
    return SampleRequest(
        messages=_messages(body.get("messages")),
        actions=_actions(body.get("actions")),
        seed=_non_negative_integer(body.get("seed"), "seed"),
        lease_turns=_lease_turns(body.get("leaseTurns")),
    )


def parse_update_request(body: dict[str, Any]) -> UpdateRequest:
    raw_decisions = body.get("decisions")
    if not isinstance(raw_decisions, list) or not raw_decisions:
        raise ValueError("decisions must be a non-empty list")
    return UpdateRequest(
        update_id=_string(body.get("updateId"), "updateId"),
        policy_version=_non_negative_integer(
            body.get("policyVersion"),
            "policyVersion",
        ),
        decisions=[_update_decision(value) for value in raw_decisions],
    )


def _update_decision(value: Any) -> UpdateDecision:
    if not isinstance(value, dict):
        raise ValueError("every decision must be an object")
    completion_token_ids = _integer_list(
        value.get("completionTokenIds"),
        "completionTokenIds",
    )
    old_token_logprobs = _number_list(
        value.get("oldTokenLogprobs"),
        "oldTokenLogprobs",
    )
    if len(completion_token_ids) != len(old_token_logprobs):
        raise ValueError("completionTokenIds and oldTokenLogprobs lengths differ")
    weight = _finite_number(value.get("weight"), "weight")
    if weight <= 0:
        raise ValueError("weight must be positive")
    thinking_token_count = _non_negative_integer(
        value.get("thinkingTokenCount"),
        "thinkingTokenCount",
    )
    if thinking_token_count >= len(completion_token_ids):
        raise ValueError("thinkingTokenCount must leave at least one action token")
    forced_thinking_suffix_token_count = _non_negative_integer(
        value.get("forcedThinkingSuffixTokenCount"),
        "forcedThinkingSuffixTokenCount",
    )
    if thinking_token_count == 0 and forced_thinking_suffix_token_count != 0:
        raise ValueError(
            "forcedThinkingSuffixTokenCount requires a thinking segment"
        )
    if thinking_token_count > 0 and not (
        0 < forced_thinking_suffix_token_count <= thinking_token_count
    ):
        raise ValueError(
            "forcedThinkingSuffixTokenCount must cover at least the closer"
            " and fit inside the thinking segment"
        )
    return UpdateDecision(
        messages=_messages(value.get("messages")),
        actions=_actions(value.get("actions")),
        lease_turns=_lease_turns(value.get("leaseTurns")),
        completion_token_ids=completion_token_ids,
        old_token_logprobs=old_token_logprobs,
        advantage=_finite_number(value.get("advantage"), "advantage"),
        weight=weight,
        thinking_token_count=thinking_token_count,
        forced_thinking_suffix_token_count=forced_thinking_suffix_token_count,
    )


def _messages(value: Any) -> list[dict[str, Any]]:
    if (
        not isinstance(value, list)
        or not value
        or any(not isinstance(entry, dict) for entry in value)
    ):
        raise ValueError("messages must be a non-empty list of objects")
    return value


def _actions(value: Any) -> list[str]:
    if (
        not isinstance(value, list)
        or len(value) < 2
        or any(not isinstance(entry, str) for entry in value)
    ):
        raise ValueError("actions must be a list of at least two strings")
    if len(set(value)) != len(value):
        raise ValueError("actions must be unique")
    return value


def _lease_turns(value: Any) -> list[int]:
    if value is None:
        return []
    if (
        not isinstance(value, list)
        or any(
            not isinstance(entry, int) or isinstance(entry, bool) or entry <= 0
            for entry in value
        )
        or len(set(value)) != len(value)
    ):
        raise ValueError("leaseTurns must be a list of unique positive integers")
    return value


def _string(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{label} must be a non-empty string")
    return value


def _non_negative_integer(value: Any, label: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise ValueError(f"{label} must be a non-negative integer")
    return value


def _integer_list(value: Any, label: str) -> list[int]:
    if (
        not isinstance(value, list)
        or not value
        or any(
            not isinstance(entry, int) or isinstance(entry, bool) or entry < 0
            for entry in value
        )
    ):
        raise ValueError(
            f"{label} must be a non-empty list of non-negative integers"
        )
    return value


def _number_list(value: Any, label: str) -> list[float]:
    if (
        not isinstance(value, list)
        or not value
        or any(
            not isinstance(entry, (int, float))
            or isinstance(entry, bool)
            or not math.isfinite(entry)
            for entry in value
        )
    ):
        raise ValueError(f"{label} must be a non-empty list of finite numbers")
    return [float(entry) for entry in value]


def _finite_number(value: Any, label: str) -> float:
    if (
        not isinstance(value, (int, float))
        or isinstance(value, bool)
        or not math.isfinite(value)
    ):
        raise ValueError(f"{label} must be finite")
    return float(value)
