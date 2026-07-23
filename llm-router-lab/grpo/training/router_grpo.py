"""Constrained action sampling and clipped episodic GRPO helpers."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Sequence

import torch


def action_completion(action: str) -> str:
    if not action or not action.isascii() or not action.isalpha() or not action.isupper():
        raise ValueError(f"invalid anonymous GRPO action {action!r}")
    return json.dumps({"action": action}, separators=(",", ":"))


@dataclass(frozen=True)
class ConstrainedChoices:
    actions: tuple[str, ...]
    completions: tuple[str, ...]
    token_ids: tuple[tuple[int, ...], ...]

    def allowed_tokens(self, prefix: Sequence[int], eos_token_id: int) -> list[int]:
        matching = [choice for choice in self.token_ids if tuple(prefix) == choice[: len(prefix)]]
        if not matching:
            raise ValueError(f"generated token prefix is outside constrained choices: {list(prefix)}")
        if any(len(choice) == len(prefix) for choice in matching):
            return [eos_token_id]
        return sorted({choice[len(prefix)] for choice in matching})

    def completion_for_tokens(self, token_ids: Sequence[int]) -> str:
        key = tuple(token_ids)
        for completion, choice_ids in zip(self.completions, self.token_ids, strict=True):
            if choice_ids == key:
                return completion
        raise ValueError(f"generated completion is outside constrained choices: {list(token_ids)}")


def constrained_choices(tokenizer: Any, actions: Sequence[str]) -> ConstrainedChoices:
    if len(actions) < 2:
        raise ValueError("GRPO sampling requires at least two actions")
    if len(set(actions)) != len(actions):
        raise ValueError("GRPO actions must be unique")
    completions = tuple(action_completion(action) for action in actions)
    token_ids = tuple(
        tuple(int(token) for token in tokenizer.encode(completion, add_special_tokens=False))
        for completion in completions
    )
    if any(not choice for choice in token_ids):
        raise ValueError("GRPO action completion tokenization must not be empty")
    if len(set(token_ids)) != len(token_ids):
        raise ValueError("GRPO action completions must tokenize distinctly")
    return ConstrainedChoices(tuple(actions), completions, token_ids)


def prompt_token_ids(tokenizer: Any, messages: list[dict[str, Any]]) -> list[int]:
    result = tokenizer.apply_chat_template(
        messages,
        tokenize=True,
        add_generation_prompt=True,
        enable_thinking=False,
    )
    # Transformers 5 BatchEncoding is dict-like without always registering as
    # a concrete dict or Mapping.
    if hasattr(result, "keys") and "input_ids" in result:
        result = result["input_ids"]
    if isinstance(result, torch.Tensor):
        result = result.tolist()
    if result and isinstance(result[0], list):
        result = result[0]
    return [int(token) for token in result]


@dataclass(frozen=True)
class PolicySample:
    completion: str
    completion_token_ids: list[int]
    token_logprobs: list[float]


@torch.inference_mode()
def sample_constrained_action(
    model: Any,
    tokenizer: Any,
    messages: list[dict[str, Any]],
    actions: Sequence[str],
    seed: int,
    temperature: float,
    max_prompt_tokens: int,
) -> PolicySample:
    if temperature <= 0 or not torch.isfinite(torch.tensor(temperature)):
        raise ValueError("GRPO sampling temperature must be positive and finite")
    prompt_ids = prompt_token_ids(tokenizer, messages)
    if not prompt_ids or len(prompt_ids) > max_prompt_tokens:
        raise ValueError(
            f"GRPO selector prompt has {len(prompt_ids)} tokens; limit is {max_prompt_tokens}"
        )
    choices = constrained_choices(tokenizer, actions)
    eos_token_id = tokenizer.eos_token_id
    if eos_token_id is None:
        raise ValueError("GRPO tokenizer must define eos_token_id")
    device = next(model.parameters()).device
    input_ids = torch.tensor([prompt_ids], dtype=torch.long, device=device)
    prompt_length = len(prompt_ids)

    def allowed_tokens(_batch_id: int, generated: torch.Tensor) -> list[int]:
        prefix = generated[prompt_length:].tolist()
        return choices.allowed_tokens(prefix, int(eos_token_id))

    devices = [torch.cuda.current_device()] if device.type == "cuda" else []
    with torch.random.fork_rng(devices=devices):
        torch.manual_seed(seed)
        if device.type == "cuda":
            torch.cuda.manual_seed_all(seed)
        generated = model.generate(
            input_ids=input_ids,
            do_sample=True,
            temperature=temperature,
            max_new_tokens=max(len(choice) for choice in choices.token_ids) + 1,
            eos_token_id=eos_token_id,
            pad_token_id=(
                tokenizer.pad_token_id
                if tokenizer.pad_token_id is not None
                else eos_token_id
            ),
            prefix_allowed_tokens_fn=allowed_tokens,
            return_dict_in_generate=True,
            output_scores=True,
            renormalize_logits=True,
        )
    generated_ids = generated.sequences[0, prompt_length:].tolist()
    if generated_ids and generated_ids[-1] == eos_token_id:
        generated_ids.pop()
    completion = choices.completion_for_tokens(generated_ids)
    if len(generated.scores) < len(generated_ids):
        raise RuntimeError("GRPO generation did not return scores for every completion token")
    token_logprobs = [
        float(torch.log_softmax(generated.scores[index][0].float(), dim=-1)[token_id])
        for index, token_id in enumerate(generated_ids)
    ]
    return PolicySample(completion, generated_ids, token_logprobs)


def constrained_completion_logprobs(
    model: Any,
    prompt_ids: Sequence[int],
    completion_ids: Sequence[int],
    choices: ConstrainedChoices,
    temperature: float,
) -> torch.Tensor:
    if tuple(completion_ids) not in choices.token_ids:
        raise ValueError("GRPO update completion is outside constrained choices")
    if not prompt_ids:
        raise ValueError("GRPO update prompt must not be empty")
    device = next(model.parameters()).device
    combined = torch.tensor(
        [list(prompt_ids) + list(completion_ids)],
        dtype=torch.long,
        device=device,
    )
    # Only the logits that predict the constrained completion are needed.
    # Materializing [prompt_length, vocabulary_size] logits for a long routing
    # prompt wastes several GiB and can OOM even when the transformer activations
    # themselves fit. The extra leading position predicts completion token 0.
    outputs = model(
        input_ids=combined,
        attention_mask=torch.ones_like(combined),
        use_cache=False,
        logits_to_keep=len(completion_ids) + 1,
    )
    token_logprobs: list[torch.Tensor] = []
    for index, token_id in enumerate(completion_ids):
        logits = outputs.logits[0, index].float() / temperature
        allowed = choices.allowed_tokens(completion_ids[:index], eos_token_id=-1)
        mask = torch.full_like(logits, -torch.inf)
        mask[allowed] = logits[allowed]
        token_logprobs.append(torch.log_softmax(mask, dim=-1)[token_id])
    return torch.stack(token_logprobs)


def batched_constrained_completion_logprobs(
    model: Any,
    decisions: Sequence[tuple[Sequence[int], Sequence[int], ConstrainedChoices]],
    temperature: float,
) -> list[torch.Tensor]:
    """Batched forward for constrained completion logprobs.

    Left-pads to a shared length with explicit position ids so every row's
    completion ends at the final position, then reuses the exact per-token
    constrained log-softmax of the sequential path. Returns one logprob tensor
    per decision, in input order.
    """
    if not decisions:
        return []
    for prompt_ids, completion_ids, choices in decisions:
        if tuple(completion_ids) not in choices.token_ids:
            raise ValueError("GRPO update completion is outside constrained choices")
        if not prompt_ids:
            raise ValueError("GRPO update prompt must not be empty")
    device = next(model.parameters()).device
    totals = [len(p) + len(c) for p, c, _ in decisions]
    padded_length = max(totals)
    keep = max(len(c) for _, c, _ in decisions) + 1
    rows = []
    masks = []
    for (prompt_ids, completion_ids, _), total in zip(decisions, totals):
        pad = padded_length - total
        rows.append([0] * pad + list(prompt_ids) + list(completion_ids))
        masks.append([0] * pad + [1] * total)
    input_ids = torch.tensor(rows, dtype=torch.long, device=device)
    attention_mask = torch.tensor(masks, dtype=torch.long, device=device)
    position_ids = (attention_mask.cumsum(dim=1) - 1).clamp(min=0)
    outputs = model(
        input_ids=input_ids,
        attention_mask=attention_mask,
        position_ids=position_ids,
        use_cache=False,
        logits_to_keep=keep,
    )
    results: list[torch.Tensor] = []
    for row, (prompt_ids, completion_ids, choices) in enumerate(decisions):
        completion_length = len(completion_ids)
        token_logprobs: list[torch.Tensor] = []
        for index, token_id in enumerate(completion_ids):
            window_index = keep - completion_length - 1 + index
            logits = outputs.logits[row, window_index].float() / temperature
            allowed = choices.allowed_tokens(list(completion_ids[:index]), eos_token_id=-1)
            mask = torch.full_like(logits, -torch.inf)
            mask[allowed] = logits[allowed]
            token_logprobs.append(torch.log_softmax(mask, dim=-1)[token_id])
        results.append(torch.stack(token_logprobs))
    return results


def clipped_grpo_loss(
    new_token_logprobs: torch.Tensor,
    old_token_logprobs: torch.Tensor,
    advantage: float,
    clip_epsilon: float,
) -> tuple[torch.Tensor, torch.Tensor]:
    if new_token_logprobs.shape != old_token_logprobs.shape:
        raise ValueError("GRPO old and new token logprobs must have the same shape")
    if new_token_logprobs.numel() == 0:
        raise ValueError("GRPO update requires at least one completion token")
    if clip_epsilon <= 0:
        raise ValueError("GRPO clip epsilon must be positive")
    # The constrained decoder defines a categorical distribution over complete
    # JSON actions. Its action probability is the product of the conditional
    # token probabilities, so the policy ratio uses the summed log-probability.
    log_ratio = (new_token_logprobs - old_token_logprobs).sum()
    ratio = torch.exp(log_ratio)
    clipped_ratio = torch.clamp(ratio, 1 - clip_epsilon, 1 + clip_epsilon)
    advantage_tensor = torch.as_tensor(
        advantage,
        dtype=new_token_logprobs.dtype,
        device=new_token_logprobs.device,
    )
    objective = torch.minimum(ratio * advantage_tensor, clipped_ratio * advantage_tensor)
    clipped = (ratio < 1 - clip_epsilon) | (ratio > 1 + clip_epsilon)
    return -objective, clipped.float()
