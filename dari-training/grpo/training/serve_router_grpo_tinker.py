"""Serve the trainable router policy on Tinker over the GRPO HTTP protocol.

A drop-in replacement for `serve_router_grpo.py`: same endpoints, same sample
and update semantics, but sampling, the forward/backward pass, the optimizer,
and checkpoints all run on Tinker instead of an attached GPU.

Action sampling. The action is a closed categorical over every legal
`{"action":X,"turns":N}` completion, exactly as the GPU constrained decoder
draws it: at each token, the log-softmax restricted to the tokens some legal
completion allows next. Tinker has no constrained decoding, but the
distribution only needs the full-vocabulary logprobs of the allowed tokens at
each *branch point* of the prefix tree over the tokenized completions:
renormalizing those gives the constrained per-token distribution exactly. So
sampling walks the tree from the root, forcing single-child nodes (logprob 0,
as in the GPU decoder) and making one `max_tokens=1` prefill per branch point
with `target_prompt_logprobs` naming only that node's children. A menu of 1000
action-by-lease completions branches only at the action letter and at each
lease digit, so a draw costs about three or four prefills, which share their
prompt prefix and hit Tinker's prefix cache, instead of 1000 full scorings.

Update. The loss is `router_grpo.clipped_grpo_loss`, run client side through
`forward_backward_custom`. Each datum's `target_tokens` is `[positions, K]`:
column 0 is the realized next token and, at action positions, the remaining
columns are its legal siblings in the tree, so the constrained log-softmax is
recomputed exactly and differentiably. Unused cells repeat column 0 and are
masked out of the loss. Tinker's built-in `ppo` loss clips per token, which is
not this objective.

Only temperature 1.0 is supported: Tinker's returned logprobs are treated as
the untempered distribution on both the sample and update sides.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
import math
import os
from pathlib import Path
import random
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import tinker
from tinker import types
import torch

from model_family import model_family_for
from policy_http import serve
from policy_requests import SampleRequest, UpdateDecision, UpdateRequest
from router_grpo import ConstrainedChoices, clipped_grpo_loss, constrained_choices

TEMPERATURE = 1.0
STATE_FILE = "tinker_policy_state.json"


@dataclass(frozen=True)
class TinkerPolicyConfig:
    output_dir: Path
    model_name: str = "Qwen/Qwen3.6-35B-A3B"
    # Resume from the newest checkpoint recorded in `output_dir`.
    resume: bool = False
    learning_rate: float = 1e-5
    lora_r: int = 32
    clip_epsilon: float = 0.2
    max_prompt_tokens: int = 32_768
    max_update_prompt_tokens: int = 16_384
    # Thinking tokens per routing decision, closer included; 0 samples the
    # action directly.
    max_thinking_tokens: int = 256
    # Chat-template reasoning effort for families that take one (Qwen3.8+:
    # low, medium, xhigh); None leaves the template default.
    reasoning_strength: str | None = None
    max_grad_norm: float = 1.0
    # Token budget per forward_backward call. A batched update carries every
    # decision from groupsPerUpdate task groups, far more than one request
    # should; Tinker accumulates gradients across calls until optim_step.
    update_chunk_tokens: int = 131_072
    seed: int = 7


@dataclass(frozen=True)
class _PreparedDecision:
    datum: types.Datum
    # Row of the target matrix that predicts completion token 0.
    first_row: int
    # Candidate columns used at each completion position.
    widths: list[int]
    decision: UpdateDecision

    def completion_logprobs(self, logprobs: torch.Tensor) -> torch.Tensor:
        """Per-token logprobs matching `router_grpo._completion_token_logprob`."""
        thinking = self.decision.thinking_token_count
        chosen_thinking = thinking - self.decision.forced_thinking_suffix_token_count
        values = []
        for index, width in enumerate(self.widths):
            row = logprobs[self.first_row + index]
            if index < chosen_thinking:
                values.append(row[0])
            elif index < thinking:
                # Forced tokens are scored against themselves: exactly 0.
                values.append(row[0] * 0.0)
            else:
                values.append(row[0] - torch.logsumexp(row[:width], dim=0))
        return torch.stack(values)


class TinkerPolicyRuntime:
    def __init__(self, config: TinkerPolicyConfig, service_client: Any) -> None:
        if config.max_thinking_tokens == 1:
            raise ValueError("a thinking budget must leave room for the closer (use 0 or >= 2)")
        self.config = config
        self.family = model_family_for(config.model_name, config.reasoning_strength)
        config.output_dir.mkdir(parents=True, exist_ok=True)
        state_path = config.output_dir / STATE_FILE
        if config.resume:
            if not state_path.is_file():
                raise ValueError(f"--resume found no checkpoint state at {state_path}")
            state = json.loads(state_path.read_text())
            for key, current in (
                ("baseModel", config.model_name),
                ("loraR", config.lora_r),
                ("temperature", TEMPERATURE),
                ("maxThinkingTokens", config.max_thinking_tokens),
                ("reasoningStrength", config.reasoning_strength),
            ):
                if state.get(key) != current:
                    raise ValueError(
                        f"checkpoint state was trained with {key}={state[key]!r},"
                        f" but this runtime is configured with {current!r}"
                    )
            self.training = service_client.create_training_client_from_state_with_optimizer(
                state["checkpointPath"]
            )
            self.policy_version = int(state["policyVersion"])
            self.applied_updates: dict[str, dict[str, Any]] = dict(state["appliedUpdates"])
        else:
            if state_path.exists():
                raise ValueError(
                    f"{state_path} already records a run; pass --resume or use a fresh --out"
                )
            self.training = service_client.create_lora_training_client(
                base_model=config.model_name,
                rank=config.lora_r,
                seed=config.seed,
            )
            self.policy_version = 0
            self.applied_updates = {}
        self.tokenizer = self.training.get_tokenizer()
        self.sampler = self.training.save_weights_and_get_sampling_client()
        self._fatal_error: str | None = None
        # _lock guards the served state (sampler, version, applied updates) and
        # is held only briefly; _update_lock serializes updates. An update runs
        # outside _lock, so sampling keeps serving the current weights while
        # the next ones train.
        self._lock = threading.Lock()
        self._update_lock = threading.Lock()

    def health(self) -> dict[str, Any]:
        last_applied = next(reversed(self.applied_updates.items()), None)
        return {
            "schemaVersion": 1,
            "kind": "grpo_policy_health",
            "model": self.config.model_name,
            "initialization": (
                "resumed_checkpoint" if self.config.resume else "base_model"
            ),
            "policyVersion": self.policy_version,
            "appliedUpdateCount": len(self.applied_updates),
            "lastAppliedUpdate": (
                None
                if last_applied is None
                else {"updateId": last_applied[0], "result": last_applied[1]}
            ),
            "maxPromptTokens": self.config.max_prompt_tokens,
            "maxUpdatePromptTokens": self.config.max_update_prompt_tokens,
            "healthy": self._fatal_error is None,
            "error": self._fatal_error,
        }

    def mark_fatal(self, message: str) -> None:
        self._fatal_error = message

    def _require_healthy(self) -> None:
        if self._fatal_error is not None:
            raise RuntimeError(self._fatal_error)

    # Sampling ---------------------------------------------------------------

    def sample(self, request: SampleRequest) -> dict[str, Any]:
        # Tinker batches concurrent requests server side, so samples run
        # unlocked against a consistent snapshot of the sampler and version.
        with self._lock:
            self._require_healthy()
            sampler, policy_version = self.sampler, self.policy_version
        thinking = self.config.max_thinking_tokens > 0
        prompt_ids = self.family.prompt_token_ids(
            self.tokenizer, request.messages, thinking
        )
        if not prompt_ids or len(prompt_ids) > self.config.max_prompt_tokens:
            raise ValueError(
                f"GRPO selector prompt has {len(prompt_ids)} tokens;"
                f" limit is {self.config.max_prompt_tokens}"
            )
        choices = constrained_choices(
            self.tokenizer, request.actions, request.lease_turns
        )
        thinking_ids, thinking_logprobs, forced = (
            self._sample_thinking(sampler, prompt_ids, request.seed)
            if thinking
            else ([], [], 0)
        )
        action_ids, action_logprobs = self._sample_action(
            sampler, prompt_ids + thinking_ids, choices, random.Random(request.seed)
        )
        sampled_thinking_ids = thinking_ids[: len(thinking_ids) - forced]
        return {
            "schemaVersion": 1,
            "kind": "grpo_policy_sample",
            "completion": choices.completion_for_tokens(action_ids),
            "reasoning": self.tokenizer.decode(
                sampled_thinking_ids, skip_special_tokens=True
            ).strip(),
            "completionTokenIds": thinking_ids + action_ids,
            "tokenLogprobs": thinking_logprobs + action_logprobs,
            "thinkingTokenCount": len(thinking_ids),
            "forcedThinkingSuffixTokenCount": forced,
            "policyVersion": policy_version,
        }

    def _sample_thinking(
        self, sampler: Any, prompt_ids: list[int], seed: int
    ) -> tuple[list[int], list[float], int]:
        """Free thinking up to the budget, then the family's forced suffix.

        Mirrors `router_grpo._sample_thinking_batch`: the sampled stop token is
        replaced by the forced closer, a budget-exhausted segment also gets the
        family's transition text, and every forced token carries logprob 0.
        """
        end_token_id = self.family.thinking_stop_token_id(self.tokenizer)
        response = sampler.sample(
            prompt=types.ModelInput.from_ints(prompt_ids),
            num_samples=1,
            sampling_params=types.SamplingParams(
                max_tokens=self.config.max_thinking_tokens - 1,
                temperature=TEMPERATURE,
                seed=seed,
                stop=[end_token_id],
            ),
        ).result()
        sequence = response.sequences[0]
        raw = [int(token) for token in sequence.tokens]
        if sequence.logprobs is None:
            raise RuntimeError("Tinker sampling returned no token logprobs")
        # Tinker reports why sampling ended and may leave the matched stop
        # token out of `tokens`, so the stop reason decides, not the tokens.
        stopped_early = sequence.stop_reason == "stop"
        produced = raw[: raw.index(end_token_id)] if end_token_id in raw else raw
        logprobs = [float(value) for value in sequence.logprobs[: len(produced)]]
        forced = self.family.forced_thinking_suffix_ids(self.tokenizer, stopped_early)
        return produced + forced, logprobs + [0.0] * len(forced), len(forced)

    def _sample_action(
        self,
        sampler: Any,
        context: list[int],
        choices: ConstrainedChoices,
        rng: random.Random,
    ) -> tuple[list[int], list[float]]:
        """Walks the completion prefix tree; one prefill per branch point."""
        prefix: list[int] = []
        logprobs: list[float] = []
        while True:
            allowed = choices.allowed_tokens(prefix, eos_token_id=-1)
            if allowed == [-1]:
                return prefix, logprobs
            if len(allowed) == 1:
                prefix.append(allowed[0])
                logprobs.append(0.0)
                continue
            constrained = _log_normalize(
                _candidate_logprobs(sampler, context + prefix, allowed)
            )
            index = rng.choices(
                range(len(allowed)), weights=[math.exp(value) for value in constrained]
            )[0]
            prefix.append(allowed[index])
            logprobs.append(constrained[index])

    # Updates ----------------------------------------------------------------

    def update(self, request: UpdateRequest) -> dict[str, Any]:
        with self._update_lock:
            with self._lock:
                self._require_healthy()
                previous_result = self.applied_updates.get(request.update_id)
                if previous_result is not None:
                    return previous_result
                if request.policy_version != self.policy_version:
                    raise ValueError(
                        f"policy version mismatch for {request.update_id}: "
                        f"requested {request.policy_version}, current {self.policy_version}"
                    )
                version = self.policy_version
                applied = dict(self.applied_updates)
            prepared, skipped_count = self._prepare_decisions(request.decisions)
            try:
                result, sampler = self._apply_update(
                    request.update_id, prepared, skipped_count, version, applied
                )
            except Exception as error:
                # Tinker accumulates gradients until optim_step, and a failure
                # after it leaves the remote weights ahead of the durable
                # checkpoint; either way only a restart is safe.
                self.mark_fatal(
                    f"Tinker update {request.update_id} failed; restart with --resume"
                    " from the last durable checkpoint before retrying"
                )
                raise RuntimeError(self._fatal_error) from error
            with self._lock:
                self.policy_version = result["policyVersion"]
                self.sampler = sampler
                self.applied_updates[request.update_id] = result
            return result

    def _apply_update(
        self,
        update_id: str,
        prepared: list[_PreparedDecision],
        skipped_count: int,
        previous_version: int,
        applied: dict[str, dict[str, Any]],
    ) -> tuple[dict[str, Any], Any]:
        total_weight = sum(entry.decision.weight for entry in prepared)
        summary = {"loss": 0.0, "clipFraction": 0.0}
        summary_lock = threading.Lock()

        def loss_fn_for(chunk: list[_PreparedDecision]):
            def loss_fn(
                _data: list[types.Datum], logprobs_list: list[torch.Tensor]
            ) -> tuple[torch.Tensor, dict[str, float]]:
                return chunk_loss(chunk, logprobs_list)

            return loss_fn

        # Each decision is weighted against the whole update's total weight,
        # so the chunks' accumulated gradients equal one full-batch step.
        def chunk_loss(
            chunk: list[_PreparedDecision], logprobs_list: list[torch.Tensor]
        ) -> tuple[torch.Tensor, dict[str, float]]:
            total = None
            chunk_summary = {"loss": 0.0, "clipFraction": 0.0}
            for entry, logprobs in zip(chunk, logprobs_list, strict=True):
                expected = (entry.datum.model_input.length, max(entry.widths))
                if tuple(logprobs.shape) != expected:
                    raise RuntimeError(
                        f"Tinker returned logprobs of shape {tuple(logprobs.shape)},"
                        f" expected per-candidate {expected}"
                    )
                current = entry.completion_logprobs(logprobs)
                loss, clipped = clipped_grpo_loss(
                    current,
                    torch.tensor(entry.decision.old_token_logprobs, dtype=current.dtype),
                    entry.decision.advantage,
                    self.config.clip_epsilon,
                    entry.decision.thinking_token_count,
                    entry.decision.forced_thinking_suffix_token_count,
                )
                weight = entry.decision.weight / total_weight
                total = loss * weight if total is None else total + loss * weight
                chunk_summary["loss"] += float(loss.detach()) * weight
                chunk_summary["clipFraction"] += float(clipped.detach()) * weight
            assert total is not None
            # Chunks' losses may run concurrently; fold each in atomically.
            with summary_lock:
                for key, value in chunk_summary.items():
                    summary[key] += value
            return total, chunk_summary

        # Keep Tinker's workers busy: every chunk's forward/backward is in
        # flight at once (each call blocks only on its own forward pass), and
        # the optimizer step is queued behind them before anything is awaited.
        # Tinker runs a training client's requests in submission order, so the
        # step still sees every chunk's gradient.
        chunks = _token_chunks(prepared, self.config.update_chunk_tokens)
        with ThreadPoolExecutor(max_workers=len(chunks)) as pool:
            backward_futures = list(
                pool.map(
                    lambda chunk: self.training.forward_backward_custom(
                        [entry.datum for entry in chunk], loss_fn_for(chunk)
                    ),
                    chunks,
                )
            )
        optim_future = self.training.optim_step(
            types.AdamParams(
                learning_rate=self.config.learning_rate,
                beta1=0.9,
                beta2=0.999,
                eps=1e-8,
                weight_decay=0.01,
                grad_clip_norm=self.config.max_grad_norm,
            )
        )
        for future in backward_futures:
            future.result()
        optim_future.result()

        next_version = previous_version + 1
        checkpoint_path = self.training.save_state(
            f"checkpoint-{next_version:04d}"
        ).result().path
        result = {
            "schemaVersion": 1,
            "kind": "grpo_policy_update",
            "previousPolicyVersion": previous_version,
            "policyVersion": next_version,
            "decisionCount": len(prepared),
            "skippedDecisionCount": skipped_count,
            "loss": summary["loss"],
            "clipFraction": summary["clipFraction"],
            "checkpointPath": checkpoint_path,
        }
        self._write_state(checkpoint_path, next_version, {**applied, update_id: result})
        return result, self.training.save_weights_and_get_sampling_client()

    def _prepare_decisions(
        self, decisions: list[UpdateDecision]
    ) -> tuple[list[_PreparedDecision], int]:
        prepared: list[_PreparedDecision] = []
        skipped_count = 0
        for decision in decisions:
            prompt_ids = self.family.prompt_token_ids(
                self.tokenizer,
                decision.messages,
                self.config.max_thinking_tokens > 0,
            )
            if len(prompt_ids) > self.config.max_update_prompt_tokens:
                skipped_count += 1
                continue
            prepared.append(
                _prepare_decision(
                    prompt_ids,
                    decision,
                    constrained_choices(
                        self.tokenizer, decision.actions, decision.lease_turns
                    ),
                )
            )
        if not prepared:
            raise ValueError(
                "GRPO update has no decisions within the training prompt limit "
                f"of {self.config.max_update_prompt_tokens} tokens"
            )
        return prepared, skipped_count

    def _write_state(
        self,
        checkpoint_path: str,
        policy_version: int,
        applied_updates: dict[str, dict[str, Any]],
    ) -> None:
        state = {
            "schemaVersion": 1,
            "baseModel": self.config.model_name,
            "modelFamily": self.family.name,
            "loraR": self.config.lora_r,
            "temperature": TEMPERATURE,
            "maxThinkingTokens": self.config.max_thinking_tokens,
            "reasoningStrength": self.config.reasoning_strength,
            "clipEpsilon": self.config.clip_epsilon,
            "learningRate": self.config.learning_rate,
            "policyVersion": policy_version,
            "checkpointPath": checkpoint_path,
            "appliedUpdates": applied_updates,
        }
        path = self.config.output_dir / STATE_FILE
        staging = path.with_name(f".{path.name}.{os.getpid()}.tmp")
        staging.write_text(json.dumps(state, indent=2) + "\n")
        staging.replace(path)


def _prepare_decision(
    prompt_ids: list[int],
    decision: UpdateDecision,
    choices: ConstrainedChoices,
) -> _PreparedDecision:
    completion = decision.completion_token_ids
    thinking = decision.thinking_token_count
    action = completion[thinking:]
    if tuple(action) not in choices.token_ids:
        raise ValueError("GRPO update completion is outside constrained choices")
    columns: list[list[int]] = []
    for index, token in enumerate(completion):
        if index < thinking:
            columns.append([token])
            continue
        allowed = choices.allowed_tokens(action[: index - thinking], eos_token_id=-1)
        columns.append([token] + [other for other in allowed if other != token])
    tokens = prompt_ids + completion
    width = max(len(column) for column in columns)
    # Row i predicts tokens[i + 1]; unused cells repeat the realized token.
    targets = torch.tensor(tokens[1:], dtype=torch.int64).unsqueeze(1).repeat(1, width)
    first_row = len(prompt_ids) - 1
    for index, column in enumerate(columns):
        targets[first_row + index, : len(column)] = torch.tensor(column)
    return _PreparedDecision(
        datum=types.Datum(
            model_input=types.ModelInput.from_ints(tokens[:-1]),
            # Dense on purpose: sparse encoding would drop real token id 0.
            loss_fn_inputs={"target_tokens": types.TensorData.from_torch(targets)},
        ),
        first_row=first_row,
        widths=[len(column) for column in columns],
        decision=decision,
    )


def _candidate_logprobs(
    sampler: Any, context: list[int], candidates: list[int]
) -> list[float]:
    """Full-vocabulary logprobs of each candidate as the next token.

    `target_prompt_logprobs` scores prompt positions, so the prompt carries one
    candidate as a placeholder and the last row names every candidate.
    """
    prompt = context + [candidates[0]]
    targets = torch.full((len(prompt) - 1, len(candidates)), -1, dtype=torch.int64)
    targets[-1] = torch.tensor(candidates, dtype=torch.int64)
    response = sampler.sample(
        prompt=types.ModelInput.from_ints(prompt),
        num_samples=1,
        sampling_params=types.SamplingParams(max_tokens=1, temperature=TEMPERATURE),
        include_prompt_logprobs=True,
        target_prompt_logprobs=types.TensorData.from_torch_sparse(targets, pad_value=-1),
    ).result()
    if response.target_prompt_logprobs is None:
        raise RuntimeError("Tinker sampling returned no target prompt logprobs")
    return [float(value) for value in response.target_prompt_logprobs.to_torch()[-1]]


def _log_normalize(logprobs: list[float]) -> list[float]:
    peak = max(logprobs)
    total = peak + math.log(sum(math.exp(value - peak) for value in logprobs))
    return [value - total for value in logprobs]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, help="local state dir with the checkpoint index")
    parser.add_argument("--model", default="Qwen/Qwen3.6-35B-A3B")
    parser.add_argument(
        "--resume",
        action="store_true",
        help=f"resume from the newest checkpoint recorded in --out/{STATE_FILE}",
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--lr", type=float, default=1e-5)
    parser.add_argument("--lora-r", type=int, default=32)
    parser.add_argument("--clip-epsilon", type=float, default=0.2)
    parser.add_argument("--max-prompt-tokens", type=int, default=32768)
    parser.add_argument("--max-update-prompt-tokens", type=int, default=16384)
    parser.add_argument("--max-thinking-tokens", type=int, default=256)
    parser.add_argument(
        "--reasoning-effort",
        choices=["low", "medium", "xhigh"],
        help="chat-template reasoning effort for Qwen3.8+ policies",
    )
    parser.add_argument("--max-grad-norm", type=float, default=1.0)
    parser.add_argument("--update-chunk-tokens", type=int, default=131_072)
    parser.add_argument("--seed", type=int, default=7)
    return parser.parse_args()


def _token_chunks(
    prepared: list[_PreparedDecision], budget: int
) -> list[list[_PreparedDecision]]:
    """Consecutive decisions grouped under a token budget; a decision larger
    than the budget gets a chunk of its own."""
    chunks: list[list[_PreparedDecision]] = []
    current: list[_PreparedDecision] = []
    tokens = 0
    for entry in prepared:
        length = entry.datum.model_input.length
        if current and tokens + length > budget:
            chunks.append(current)
            current, tokens = [], 0
        current.append(entry)
        tokens += length
    if current:
        chunks.append(current)
    return chunks

def main() -> None:
    args = parse_args()
    if not os.environ.get("TINKER_API_KEY"):
        raise SystemExit("Tinker policy serving requires TINKER_API_KEY")
    config = TinkerPolicyConfig(
        output_dir=Path(args.out),
        model_name=args.model,
        resume=args.resume,
        learning_rate=args.lr,
        lora_r=args.lora_r,
        clip_epsilon=args.clip_epsilon,
        max_prompt_tokens=args.max_prompt_tokens,
        max_update_prompt_tokens=args.max_update_prompt_tokens,
        max_thinking_tokens=args.max_thinking_tokens,
        reasoning_strength=args.reasoning_effort,
        max_grad_norm=args.max_grad_norm,
        update_chunk_tokens=args.update_chunk_tokens,
        seed=args.seed,
    )
    serve(TinkerPolicyRuntime(config, tinker.ServiceClient()), args.host, args.port)


if __name__ == "__main__":
    main()
