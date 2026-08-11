"""Constrained action sampling and clipped episodic GRPO helpers."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Sequence

import torch


def action_completion(action: str, lease_turns: int | None = None) -> str:
    if not action or not action.isascii() or not action.isalpha() or not action.isupper():
        raise ValueError(f"invalid anonymous GRPO action {action!r}")
    if lease_turns is None:
        return json.dumps({"action": action}, separators=(",", ":"))
    if not isinstance(lease_turns, int) or isinstance(lease_turns, bool) or lease_turns <= 0:
        raise ValueError(f"invalid GRPO lease turns {lease_turns!r}")
    return json.dumps({"action": action, "turns": lease_turns}, separators=(",", ":"))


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


def constrained_choices(
    tokenizer: Any,
    actions: Sequence[str],
    lease_turns: Sequence[int] = (),
) -> ConstrainedChoices:
    """Enumerates every legal completion as one categorical choice.

    Without leases each action is one completion; with a lease menu the
    choices are the full action-by-lease cross product, so the policy picks
    the model and its commitment length in a single exact categorical draw.
    """
    if len(actions) < 2:
        raise ValueError("GRPO sampling requires at least two actions")
    if len(set(actions)) != len(actions):
        raise ValueError("GRPO actions must be unique")
    if len(set(lease_turns)) != len(lease_turns):
        raise ValueError("GRPO lease turns must be unique")
    completions = tuple(
        action_completion(action, lease)
        for action in actions
        for lease in (lease_turns if lease_turns else (None,))
    )
    token_ids = tuple(
        tuple(int(token) for token in tokenizer.encode(completion, add_special_tokens=False))
        for completion in completions
    )
    if any(not choice for choice in token_ids):
        raise ValueError("GRPO action completion tokenization must not be empty")
    if len(set(token_ids)) != len(token_ids):
        raise ValueError("GRPO action completions must tokenize distinctly")
    return ConstrainedChoices(tuple(actions), completions, token_ids)


THINKING_END_TOKEN = "</think>"

# The Qwen3 report's sanctioned budget-exhaustion protocol: when thinking hits
# the budget, this transition is inserted before the closer so the model
# commits to an answer from its accumulated reasoning instead of being cut off
# mid-thought. The ability is emergent from thinking-mode fusion, not trained,
# but it is the interface the model family is documented to honor.
THINKING_TRUNCATION_TEXT = (
    "\nConsidering the limited time by the user, I have to give the solution"
    " based on the thinking directly now.\n"
)


def thinking_truncation_token_ids(tokenizer: Any) -> list[int]:
    token_ids = [
        int(token)
        for token in tokenizer.encode(THINKING_TRUNCATION_TEXT, add_special_tokens=False)
    ]
    if not token_ids:
        raise ValueError("GRPO thinking truncation text must not tokenize to nothing")
    return token_ids


def thinking_end_token_id(tokenizer: Any) -> int:
    """The token that closes a thinking segment.

    Sampling always terminates thinking with this exact token, so a tokenizer
    without it cannot support a thinking budget and must say so rather than
    silently routing without one.
    """
    token_id = tokenizer.convert_tokens_to_ids(THINKING_END_TOKEN)
    if token_id is None or token_id == getattr(tokenizer, "unk_token_id", None):
        raise ValueError(
            f"GRPO thinking requires a tokenizer with a {THINKING_END_TOKEN} token"
        )
    return int(token_id)


def prompt_token_ids(
    tokenizer: Any,
    messages: list[dict[str, Any]],
    enable_thinking: bool = False,
) -> list[int]:
    result = tokenizer.apply_chat_template(
        messages,
        tokenize=True,
        add_generation_prompt=True,
        enable_thinking=enable_thinking,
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
    # Leading tokens of the completion that form the thinking segment. The
    # remainder is the constrained action JSON.
    thinking_token_count: int = 0
    # Trailing thinking tokens that were forced rather than sampled: the closer
    # alone when the model stopped on its own, or the budget-exhaustion
    # transition plus the closer when it ran out. Forced tokens carry logprob 0
    # on both the sampling and recompute sides, so they never enter the ratio.
    forced_thinking_suffix_token_count: int = 0


@dataclass(frozen=True)
class ActionSampleRequest:
    messages: list[dict[str, Any]]
    actions: Sequence[str]
    seed: int
    # Lease lengths the policy may commit to; empty menus sample bare actions.
    lease_turns: Sequence[int] = ()


@torch.inference_mode()
def sample_constrained_actions(
    model: Any,
    tokenizer: Any,
    requests: Sequence[ActionSampleRequest],
    temperature: float,
    max_prompt_tokens: int,
    max_thinking_tokens: int = 0,
) -> list[PolicySample]:
    """Samples one constrained action per request in a single batched pass.

    Decode here is dominated by fixed per-step cost rather than per-token work,
    so a batch of concurrent decisions costs barely more per step than one
    decision does. Rows are left-padded, which puts every generated token at the
    same offset and lets all per-row slices share one index.

    Batching makes the draw depend on the batch as a whole, so a decision is no
    longer reproducible from its own seed alone. The seeds still determine the
    batch's draw jointly, and the sampled tokens and their logprobs are recorded
    per decision, which is what the policy ratio actually consumes.
    """
    if not requests:
        raise ValueError("GRPO sampling requires at least one request")
    if temperature <= 0 or not torch.isfinite(torch.tensor(temperature)):
        raise ValueError("GRPO sampling temperature must be positive and finite")
    thinking = max_thinking_tokens > 0
    prompts: list[list[int]] = []
    for request in requests:
        prompt_ids = prompt_token_ids(
            tokenizer, request.messages, enable_thinking=thinking
        )
        if not prompt_ids or len(prompt_ids) > max_prompt_tokens:
            raise ValueError(
                f"GRPO selector prompt has {len(prompt_ids)} tokens; limit is {max_prompt_tokens}"
            )
        prompts.append(prompt_ids)
    choices = [
        constrained_choices(tokenizer, request.actions, request.lease_turns)
        for request in requests
    ]
    eos_token_id = tokenizer.eos_token_id
    if eos_token_id is None:
        raise ValueError("GRPO tokenizer must define eos_token_id")
    pad_token_id = (
        tokenizer.pad_token_id if tokenizer.pad_token_id is not None else eos_token_id
    )
    device = next(model.parameters()).device

    devices = [torch.cuda.current_device()] if device.type == "cuda" else []
    with torch.random.fork_rng(devices=devices):
        seed = _batch_seed(requests)
        torch.manual_seed(seed)
        if device.type == "cuda":
            torch.cuda.manual_seed_all(seed)
        thinking_segments = (
            _sample_thinking_batch(
                model,
                tokenizer,
                prompts,
                temperature,
                max_thinking_tokens,
                pad_token_id,
                device,
            )
            if thinking
            else [([], [], 0) for _ in prompts]
        )
        action_prompts = [
            prompt + segment
            for prompt, (segment, _, _) in zip(prompts, thinking_segments, strict=True)
        ]
        input_ids, attention_mask, width = _left_pad(
            action_prompts, pad_token_id, device
        )

        def allowed_tokens(batch_id: int, generated: torch.Tensor) -> list[int]:
            prefix = generated[width:].tolist()
            # Completions differ in token length once leases join the action,
            # so rows finish at different steps and generation keeps invoking
            # this for finished rows as it pads them out. Everything from the
            # row's own eos onward is padding, not choice prefix.
            if int(eos_token_id) in prefix:
                return [pad_token_id]
            return choices[batch_id].allowed_tokens(prefix, int(eos_token_id))

        generated = model.generate(
            input_ids=input_ids,
            attention_mask=attention_mask,
            do_sample=True,
            temperature=temperature,
            max_new_tokens=max(
                len(choice) for row in choices for choice in row.token_ids
            )
            + 1,
            eos_token_id=eos_token_id,
            pad_token_id=pad_token_id,
            prefix_allowed_tokens_fn=allowed_tokens,
            return_dict_in_generate=True,
            output_scores=True,
            renormalize_logits=True,
        )

    samples: list[PolicySample] = []
    for row, (thinking_ids, thinking_logprobs, forced_suffix) in enumerate(
        thinking_segments
    ):
        action_ids = _truncate_at(
            generated.sequences[row, width:].tolist(), int(eos_token_id)
        )
        completion = choices[row].completion_for_tokens(action_ids)
        action_logprobs = _row_logprobs(generated.scores, row, action_ids)
        samples.append(
            PolicySample(
                completion,
                thinking_ids + action_ids,
                thinking_logprobs + action_logprobs,
                len(thinking_ids),
                forced_suffix,
            )
        )
    return samples


def _sample_thinking_batch(
    model: Any,
    tokenizer: Any,
    prompts: Sequence[Sequence[int]],
    temperature: float,
    max_thinking_tokens: int,
    pad_token_id: int,
    device: Any,
) -> list[tuple[list[int], list[float], int]]:
    """Samples a bounded thinking segment per row, each ending in `</think>`.

    Rows that emit `</think>` within the budget keep their own reasoning and
    get only the closer forced. Rows that exhaust the budget get the Qwen
    budget-exhaustion transition forced in before the closer, so the model
    answers from its accumulated thinking instead of an abrupt cut. Every
    forced token carries logprob 0; recomputing those positions against
    themselves also gives exactly 0, so forced text never enters the policy
    ratio. Returns per row: token ids, logprobs, and how many trailing tokens
    were forced. Rows that stop early are padded out by generation and are cut
    back to their own closer here.
    """
    end_token_id = thinking_end_token_id(tokenizer)
    truncation_ids = thinking_truncation_token_ids(tokenizer)
    input_ids, attention_mask, width = _left_pad(prompts, pad_token_id, device)
    generated = model.generate(
        input_ids=input_ids,
        attention_mask=attention_mask,
        do_sample=True,
        temperature=temperature,
        max_new_tokens=max_thinking_tokens - 1,
        eos_token_id=end_token_id,
        pad_token_id=pad_token_id,
        return_dict_in_generate=True,
        output_scores=True,
        renormalize_logits=True,
    )
    segments: list[tuple[list[int], list[float], int]] = []
    for row in range(len(prompts)):
        raw = generated.sequences[row, width:].tolist()
        produced = _truncate_at(raw, end_token_id)
        logprobs = _row_logprobs(generated.scores, row, produced)
        stopped_early = end_token_id in raw
        forced = [end_token_id] if stopped_early else truncation_ids + [end_token_id]
        segments.append((produced + forced, logprobs + [0.0] * len(forced), len(forced)))
    return segments


def _left_pad(
    sequences: Sequence[Sequence[int]], pad_token_id: int, device: Any
) -> tuple[torch.Tensor, torch.Tensor, int]:
    """Left-pads rows so generated tokens start at a common offset."""
    width = max(len(sequence) for sequence in sequences)
    input_ids = torch.full(
        (len(sequences), width), pad_token_id, dtype=torch.long, device=device
    )
    attention_mask = torch.zeros(
        (len(sequences), width), dtype=torch.long, device=device
    )
    for row, sequence in enumerate(sequences):
        start = width - len(sequence)
        input_ids[row, start:] = torch.tensor(
            list(sequence), dtype=torch.long, device=device
        )
        attention_mask[row, start:] = 1
    return input_ids, attention_mask, width


def _truncate_at(tokens: list[int], stop_token_id: int) -> list[int]:
    return tokens[: tokens.index(stop_token_id)] if stop_token_id in tokens else tokens


def _row_logprobs(
    scores: Sequence[torch.Tensor], row: int, token_ids: Sequence[int]
) -> list[float]:
    if len(scores) < len(token_ids):
        raise RuntimeError("GRPO generation did not return scores for every token")
    return [
        float(torch.log_softmax(scores[index][row].float(), dim=-1)[token_id])
        for index, token_id in enumerate(token_ids)
    ]


def _batch_seed(requests: Sequence[ActionSampleRequest]) -> int:
    seed = 0
    for request in requests:
        seed = (seed * 1_000_003 + request.seed) % (2**63)
    return seed


@dataclass(frozen=True)
class CompletionLogprobRequest:
    prompt_ids: Sequence[int]
    completion_ids: Sequence[int]
    choices: ConstrainedChoices
    thinking_token_count: int = 0
    # Trailing thinking tokens that were forced at sampling time (closer, plus
    # the budget-exhaustion transition when the budget ran out).
    forced_thinking_suffix_token_count: int = 0


def _validated_request(request: CompletionLogprobRequest) -> None:
    if not request.prompt_ids:
        raise ValueError("GRPO update prompt must not be empty")
    thinking = request.thinking_token_count
    forced = request.forced_thinking_suffix_token_count
    if thinking == 0 and forced != 0:
        raise ValueError("GRPO update forced thinking suffix requires a thinking segment")
    if thinking > 0 and not 0 < forced <= thinking:
        raise ValueError(
            "GRPO update forced thinking suffix must cover at least the closer"
            " and fit inside the thinking segment"
        )
    action = request.completion_ids[thinking:]
    if tuple(action) not in request.choices.token_ids:
        raise ValueError("GRPO update completion is outside constrained choices")


def _completion_token_logprob(
    logits: torch.Tensor,
    request: CompletionLogprobRequest,
    index: int,
    temperature: float,
) -> torch.Tensor:
    """Per-token logprob under the same distribution the sampler drew from.

    Thinking tokens were sampled free-form, so they are scored over the whole
    vocabulary; the forced suffix that ends the segment (transition text and
    closer) is scored against itself and contributes exactly 0; the action
    tokens keep the constrained log-softmax that makes the action a closed
    categorical draw.
    """
    scaled = logits.float() / temperature
    token_id = request.completion_ids[index]
    thinking = request.thinking_token_count
    if index < thinking - request.forced_thinking_suffix_token_count:
        return torch.log_softmax(scaled, dim=-1)[token_id]
    allowed = (
        [token_id]
        if index < thinking
        else request.choices.allowed_tokens(
            list(request.completion_ids[thinking:index]), eos_token_id=-1
        )
    )
    mask = torch.full_like(scaled, -torch.inf)
    mask[allowed] = scaled[allowed]
    return torch.log_softmax(mask, dim=-1)[token_id]


def constrained_completion_logprobs(
    model: Any,
    prompt_ids: Sequence[int],
    completion_ids: Sequence[int],
    choices: ConstrainedChoices,
    temperature: float,
    thinking_token_count: int = 0,
    forced_thinking_suffix_token_count: int = 0,
) -> torch.Tensor:
    request = CompletionLogprobRequest(
        prompt_ids,
        completion_ids,
        choices,
        thinking_token_count,
        forced_thinking_suffix_token_count,
    )
    _validated_request(request)
    device = next(model.parameters()).device
    combined = torch.tensor(
        [list(prompt_ids) + list(completion_ids)],
        dtype=torch.long,
        device=device,
    )
    # Only the logits that predict the completion are needed. Materializing
    # [prompt_length, vocabulary_size] logits for a long routing prompt wastes
    # several GiB and can OOM even when the transformer activations themselves
    # fit. The extra leading position predicts completion token 0. A thinking
    # budget widens this window from ~8 positions to the budget plus the action,
    # so the kept logits grow proportionally: keep the budget in mind alongside
    # the update batch size.
    outputs = model(
        input_ids=combined,
        attention_mask=torch.ones_like(combined),
        use_cache=False,
        logits_to_keep=len(completion_ids) + 1,
    )
    return torch.stack(
        [
            _completion_token_logprob(outputs.logits[0, index], request, index, temperature)
            for index in range(len(completion_ids))
        ]
    )


def batched_constrained_completion_logprobs(
    model: Any,
    decisions: Sequence[CompletionLogprobRequest],
    temperature: float,
) -> list[torch.Tensor]:
    """Batched forward for completion logprobs.

    Left-pads to a shared length with explicit position ids so every row's
    completion ends at the final position, then reuses the exact per-token
    log-softmax of the sequential path. Returns one logprob tensor per decision,
    in input order.
    """
    if not decisions:
        return []
    for request in decisions:
        _validated_request(request)
    device = next(model.parameters()).device
    totals = [len(request.prompt_ids) + len(request.completion_ids) for request in decisions]
    padded_length = max(totals)
    keep = max(len(request.completion_ids) for request in decisions) + 1
    rows = []
    masks = []
    for request, total in zip(decisions, totals):
        pad = padded_length - total
        rows.append([0] * pad + list(request.prompt_ids) + list(request.completion_ids))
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
    for row, request in enumerate(decisions):
        completion_length = len(request.completion_ids)
        results.append(
            torch.stack(
                [
                    _completion_token_logprob(
                        outputs.logits[row, keep - completion_length - 1 + index],
                        request,
                        index,
                        temperature,
                    )
                    for index in range(completion_length)
                ]
            )
        )
    return results


def clipped_grpo_loss(
    new_token_logprobs: torch.Tensor,
    old_token_logprobs: torch.Tensor,
    advantage: float,
    clip_epsilon: float,
    thinking_token_count: int = 0,
    forced_thinking_suffix_token_count: int = 0,
) -> tuple[torch.Tensor, torch.Tensor]:
    """Clipped surrogate over the action, plus the thinking segment when present.

    The action term is unchanged: the constrained decoder defines a categorical
    distribution over complete JSON actions, whose probability is the product of
    the conditional token probabilities, so its policy ratio is the summed
    log-probability.

    Thinking gets its own clipped term because folding it into that sum would
    trade one bias for another. Summed, a 200-token rationale moves the ratio
    five times as far as a 40-token one for the same per-token drift; averaged
    together with the action, the ~8 action tokens — the only ones that decide
    the reward — would contribute a few percent of the gradient. So the thinking
    ratio is a per-token mean, keeping it length-neutral, and the action keeps
    its full weight. Verbosity is governed by the reward's thinking-length
    penalty, not by this term.
    """
    if new_token_logprobs.shape != old_token_logprobs.shape:
        raise ValueError("GRPO old and new token logprobs must have the same shape")
    if clip_epsilon <= 0:
        raise ValueError("GRPO clip epsilon must be positive")
    if thinking_token_count < 0 or thinking_token_count >= new_token_logprobs.numel():
        raise ValueError("GRPO update requires at least one action token")
    if not 0 <= forced_thinking_suffix_token_count <= thinking_token_count:
        raise ValueError(
            "GRPO forced thinking suffix must fit inside the thinking segment"
        )
    advantage_tensor = torch.as_tensor(
        advantage,
        dtype=new_token_logprobs.dtype,
        device=new_token_logprobs.device,
    )
    log_ratios = new_token_logprobs - old_token_logprobs
    objective, clipped = _clipped_objective(
        log_ratios[thinking_token_count:].sum(), advantage_tensor, clip_epsilon
    )
    # Forced tokens (the budget-exhaustion transition and closer) carry zero
    # log-ratio on both sides; averaging over them would pull the thinking
    # surrogate toward neutral, so the mean covers only policy-chosen tokens.
    chosen_thinking_count = thinking_token_count - forced_thinking_suffix_token_count
    if chosen_thinking_count > 0:
        thinking_objective, thinking_clipped = _clipped_objective(
            log_ratios[:chosen_thinking_count].mean(), advantage_tensor, clip_epsilon
        )
        objective = objective + thinking_objective
        clipped = (clipped + thinking_clipped) / 2
    return -objective, clipped


def _clipped_objective(
    log_ratio: torch.Tensor,
    advantage: torch.Tensor,
    clip_epsilon: float,
) -> tuple[torch.Tensor, torch.Tensor]:
    ratio = torch.exp(log_ratio)
    clipped_ratio = torch.clamp(ratio, 1 - clip_epsilon, 1 + clip_epsilon)
    objective = torch.minimum(ratio * advantage, clipped_ratio * advantage)
    clipped = (ratio < 1 - clip_epsilon) | (ratio > 1 + clip_epsilon)
    return objective, clipped.float()
