"""The GRPO optimizer step, and nothing else."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import torch

from router_grpo import (
    CompletionLogprobRequest,
    batched_constrained_completion_logprobs,
    clipped_grpo_loss,
    constrained_choices,
)


@dataclass(frozen=True)
class TrainingDecision:
    prompt_ids: list[int]
    actions: list[str]
    lease_turns: list[int]
    completion_token_ids: list[int]
    old_token_logprobs: list[float]
    advantage: float
    weight: float
    thinking_token_count: int
    forced_thinking_suffix_token_count: int


@dataclass(frozen=True)
class TrainingResult:
    loss: float
    clip_fraction: float


def train_step(
    model: Any,
    tokenizer: Any,
    optimizer: torch.optim.Optimizer,
    decisions: list[TrainingDecision],
    *,
    temperature: float,
    clip_epsilon: float,
    max_grad_norm: float,
    batch_size: int = 1,
    batch_token_budget: int = 0,
) -> TrainingResult:
    """Apply one optimizer step over a group of routed decisions."""
    total_weight = sum(decision.weight for decision in decisions)
    if total_weight <= 0:
        raise ValueError("GRPO decision weights must sum to a positive value")

    model.train()
    optimizer.zero_grad(set_to_none=True)
    weighted_loss = 0.0
    weighted_clip = 0.0

    batch_size = max(1, batch_size)
    ordered = decisions if batch_size == 1 else sorted(decisions, key=_token_count)
    for batch in _batches(ordered, batch_size, batch_token_budget):
        new_logprobs = batched_constrained_completion_logprobs(
            model,
            [
                CompletionLogprobRequest(
                    decision.prompt_ids,
                    decision.completion_token_ids,
                    constrained_choices(tokenizer, decision.actions, decision.lease_turns),
                    decision.thinking_token_count,
                    decision.forced_thinking_suffix_token_count,
                )
                for decision in batch
            ],
            temperature,
        )

        batch_loss = None
        for decision, current_logprobs in zip(batch, new_logprobs, strict=True):
            rollout_logprobs = torch.tensor(
                decision.old_token_logprobs,
                dtype=current_logprobs.dtype,
                device=current_logprobs.device,
            )
            loss, clipped = clipped_grpo_loss(
                current_logprobs,
                rollout_logprobs,
                decision.advantage,
                clip_epsilon,
                decision.thinking_token_count,
                decision.forced_thinking_suffix_token_count,
            )
            weight = decision.weight / total_weight
            weighted = loss * weight
            batch_loss = weighted if batch_loss is None else batch_loss + weighted
            weighted_loss += float(loss.detach()) * weight
            weighted_clip += float(clipped.detach()) * weight

        if batch_loss is not None:
            batch_loss.backward()

    torch.nn.utils.clip_grad_norm_(
        [parameter for parameter in model.parameters() if parameter.requires_grad],
        max_grad_norm,
    )
    optimizer.step()
    return TrainingResult(loss=weighted_loss, clip_fraction=weighted_clip)


def _token_count(decision: TrainingDecision) -> int:
    return len(decision.prompt_ids) + len(decision.completion_token_ids)


def _batches(
    decisions: list[TrainingDecision],
    max_count: int,
    token_budget: int,
) -> list[list[TrainingDecision]]:
    batches: list[list[TrainingDecision]] = []
    current: list[TrainingDecision] = []
    current_tokens = 0

    for decision in decisions:
        tokens = _token_count(decision)
        over_budget = token_budget > 0 and current and current_tokens + tokens > token_budget
        if len(current) >= max_count or over_budget:
            batches.append(current)
            current = []
            current_tokens = 0
        current.append(decision)
        current_tokens += tokens

    if current:
        batches.append(current)
    return batches
