"""In-process GRPO policy lifecycle: sample, update, and checkpoint."""

from __future__ import annotations

from dataclasses import dataclass, field
import json
from pathlib import Path
import os
import queue
import shutil
import threading
import time
from typing import Any

import torch

from model_family import model_family_for
from policy_requests import SampleRequest, UpdateDecision, UpdateRequest
from router_grpo import (
    ActionSampleRequest,
    CompletionLogprobRequest,
    batched_constrained_completion_logprobs,
    clipped_grpo_loss,
    constrained_choices,
    constrained_completion_logprobs,
    sample_constrained_actions,
)


@dataclass(frozen=True)
class GrpoPolicyConfig:
    output_dir: Path
    model_name: str = "Qwen/Qwen3.6-35B-A3B"
    # Chat-template reasoning level; required for Muse models, rejected for Qwen.
    reasoning_strength: str | None = None
    resume_checkpoint: Path | None = None
    learning_rate: float = 1e-5
    lora_r: int = 32
    lora_alpha: int = 64
    clip_epsilon: float = 0.2
    temperature: float = 1.0
    max_prompt_tokens: int = 32_768
    # Thinking tokens the policy may spend per routing decision, closer
    # included. 0 samples the action directly, as before thinking existed.
    max_thinking_tokens: int = 0
    # Concurrent decisions coalesced into one batched decode. Trajectories run
    # independently and queue behind each other anyway, so batching them costs
    # almost nothing per extra row and multiplies sampling throughput.
    max_sample_batch_size: int = 8
    sample_batch_wait_seconds: float = 0.05
    # Total prompt volume allowed in one decode. Late-turn routing prompts grow
    # to tens of thousands of tokens; a full-width batch of them OOMs two H100s
    # and leaves cuDNN wedged, so long-prompt batches shrink instead.
    max_sample_batch_prompt_chars: int = 120_000
    update_batch_size: int = 1
    update_batch_token_budget: int = 0
    max_update_prompt_tokens: int = 16_384
    max_grad_norm: float = 1.0
    seed: int = 7


@dataclass(frozen=True)
class PreparedDecision:
    prompt_ids: list[int]
    actions: list[str]
    lease_turns: list[int]
    completion_token_ids: list[int]
    old_token_logprobs: list[float]
    advantage: float
    weight: float
    thinking_token_count: int
    forced_thinking_suffix_token_count: int


@dataclass
class _PendingSample:
    """One in-flight `/sample` call awaiting its row of a batched decode."""

    request: SampleRequest
    event: threading.Event = field(default_factory=threading.Event)
    result: dict[str, Any] = field(default_factory=dict)
    error: Exception | None = None


def _pending_prompt_chars(pending: _PendingSample) -> int:
    return sum(len(str(message.get("content", ""))) for message in pending.request.messages)


class GrpoPolicyRuntime:
    def __init__(self, config: GrpoPolicyConfig) -> None:
        self.config = config
        self.config.output_dir.mkdir(parents=True, exist_ok=True)
        torch.manual_seed(config.seed)
        torch.cuda.manual_seed_all(config.seed)
        torch.backends.cuda.matmul.allow_tf32 = True

        adapter = (
            str(config.resume_checkpoint)
            if config.resume_checkpoint is not None
            else None
        )
        # Quantized deployments serve a pinned checkpoint: no optimizer, no
        # /update. Training stays bf16.
        self.inference_only = os.environ.get("GRPO_QUANT", "bf16") != "bf16"
        self.family = model_family_for(config.model_name, config.reasoning_strength)
        self.tokenizer, self.model = self.family.load(
            config.model_name,
            adapter,
            trainable=not self.inference_only,
            lora_r=config.lora_r,
            lora_alpha=config.lora_alpha,
        )
        self.optimizer = (
            None if self.inference_only else optimizer_for(self.model, config.learning_rate)
        )
        self.policy_version = 0
        self.applied_updates: dict[str, dict[str, Any]] = {}
        self._fatal_error: str | None = None
        if config.resume_checkpoint is not None:
            self._load_training_state(config.resume_checkpoint)
        self._lock = threading.Lock()
        self._sample_queue: queue.Queue[_PendingSample] = queue.Queue()
        threading.Thread(target=self._drain_sample_queue, daemon=True).start()

    def health(self) -> dict[str, Any]:
        last_applied = next(reversed(self.applied_updates.items()), None)
        return {
            "schemaVersion": 1,
            "kind": "grpo_policy_health",
            "model": self.config.model_name,
            "initialization": (
                "base_model"
                if self.config.resume_checkpoint is None
                else "resumed_checkpoint"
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

    def sample(self, request: SampleRequest) -> dict[str, Any]:
        """Hands the request to the batching worker and waits for its row.

        Callers stay one-request-in, one-response-out; the coalescing is
        entirely inside the worker.
        """
        pending = _PendingSample(request)
        self._sample_queue.put(pending)
        pending.event.wait()
        if pending.error is not None:
            raise pending.error
        return pending.result

    def _drain_sample_queue(self) -> None:
        carried: _PendingSample | None = None
        while True:
            batch = [carried if carried is not None else self._sample_queue.get()]
            carried = None
            deadline = time.monotonic() + self.config.sample_batch_wait_seconds
            # Batches are capped by prompt volume as well as row count: late-turn
            # prompts run to tens of thousands of tokens, and a full-width batch
            # of them is what drove the H100s into OOM and a wedged cuDNN state.
            prompt_chars = _pending_prompt_chars(batch[0])
            while len(batch) < self.config.max_sample_batch_size:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                try:
                    pending = self._sample_queue.get(timeout=remaining)
                except queue.Empty:
                    break
                # A row that would push the batch over the cap seeds the next
                # batch instead of riding along past the budget.
                if prompt_chars + _pending_prompt_chars(pending) > (
                    self.config.max_sample_batch_prompt_chars
                ):
                    carried = pending
                    break
                batch.append(pending)
                prompt_chars += _pending_prompt_chars(pending)
            self._run_sample_batch(batch)

    def _run_sample_batch(self, batch: list[_PendingSample]) -> None:
        """Decodes one batch and hands every row back to its waiting caller.

        Every pending event is set on the way out, including on failure: this
        worker is the only thing that can wake a `/sample` caller, so letting an
        exception escape before signalling would stall the run rather than fail
        it.
        """
        started = time.monotonic()
        try:
            with self._lock:
                self._require_healthy()
                self.model.eval()
                samples = sample_constrained_actions(
                    self.model,
                    self.tokenizer,
                    self.family,
                    [
                        ActionSampleRequest(
                            pending.request.messages,
                            pending.request.actions,
                            pending.request.seed,
                            pending.request.lease_turns,
                        )
                        for pending in batch
                    ],
                    self.config.temperature,
                    self.config.max_prompt_tokens,
                    self.config.max_thinking_tokens,
                )
                policy_version = self.policy_version
            for pending, sampled in zip(batch, samples, strict=True):
                pending.result = {
                    "schemaVersion": 1,
                    "kind": "grpo_policy_sample",
                    "completion": sampled.completion,
                    "completionTokenIds": sampled.completion_token_ids,
                    "tokenLogprobs": sampled.token_logprobs,
                    "thinkingTokenCount": sampled.thinking_token_count,
                    "forcedThinkingSuffixTokenCount": (
                        sampled.forced_thinking_suffix_token_count
                    ),
                    "policyVersion": policy_version,
                }
            elapsed = time.monotonic() - started
            print(
                f"policy-server sampled batch of {len(batch)} in {elapsed:.1f}s "
                f"({elapsed / len(batch):.1f}s per decision)",
                flush=True,
            )
        except Exception as error:
            for pending in batch:
                if not pending.result:
                    pending.error = error
        finally:
            # Each batch churns through several GiB of transient score tensors;
            # releasing them back to the driver keeps hours-long serving from
            # creeping into the OOM that wedges cuDNN.
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
            for pending in batch:
                pending.event.set()

    def update(self, request: UpdateRequest) -> dict[str, Any]:
        with self._lock:
            self._require_healthy()
            if self.inference_only:
                raise ValueError(
                    "this deployment serves a pinned quantized checkpoint and does not train"
                )
            previous_result = self.applied_updates.get(request.update_id)
            if previous_result is not None:
                return previous_result
            if request.policy_version != self.policy_version:
                raise ValueError(
                    f"policy version mismatch for {request.update_id}: "
                    f"requested {request.policy_version}, current {self.policy_version}"
                )
            try:
                result = self._apply_update(request)
            except Exception:
                if self.optimizer is not None:
                    self.optimizer.zero_grad(set_to_none=True)
                self.model.eval()
                if torch.cuda.is_available():
                    torch.cuda.empty_cache()
                raise
            self.applied_updates[request.update_id] = result
            return result

    def mark_fatal(self, message: str) -> None:
        self._fatal_error = message

    def _apply_update(self, request: UpdateRequest) -> dict[str, Any]:
        if self.optimizer is None:
            raise RuntimeError("updates require a trainable (bf16) deployment")
        decisions, skipped_count = self._prepare_decisions(request.decisions)
        total_weight = sum(decision.weight for decision in decisions)
        if total_weight <= 0:
            raise ValueError("GRPO update decision weights must sum to a positive value")

        self.model.train()
        self.optimizer.zero_grad(set_to_none=True)
        weighted_loss = 0.0
        weighted_clip = 0.0
        batch_size = max(1, self.config.update_batch_size)
        if batch_size == 1:
            for decision in decisions:
                loss, clipped = self._decision_loss(decision)
                normalized_weight = decision.weight / total_weight
                (loss * normalized_weight).backward()
                weighted_loss += float(loss.detach()) * normalized_weight
                weighted_clip += float(clipped.detach()) * normalized_weight
        else:
            # Length-sorted chunks keep padding waste low; the per-decision
            # clipped-loss math is unchanged, only the forward is batched.
            ordered = sorted(
                decisions,
                key=lambda decision: len(decision.prompt_ids) + len(decision.completion_token_ids),
            )
            for chunk in _pack_decision_chunks(
                ordered, batch_size, self.config.update_batch_token_budget
            ):
                logprob_rows = batched_constrained_completion_logprobs(
                    self.model,
                    [
                        CompletionLogprobRequest(
                            decision.prompt_ids,
                            decision.completion_token_ids,
                            constrained_choices(
                                self.tokenizer, decision.actions, decision.lease_turns
                            ),
                            decision.thinking_token_count,
                            decision.forced_thinking_suffix_token_count,
                        )
                        for decision in chunk
                    ],
                    self.config.temperature,
                )
                chunk_loss = None
                for decision, new_logprobs in zip(chunk, logprob_rows):
                    old_logprobs = torch.tensor(
                        decision.old_token_logprobs,
                        dtype=new_logprobs.dtype,
                        device=new_logprobs.device,
                    )
                    loss, clipped = clipped_grpo_loss(
                        new_logprobs,
                        old_logprobs,
                        decision.advantage,
                        self.config.clip_epsilon,
                        decision.thinking_token_count,
                        decision.forced_thinking_suffix_token_count,
                    )
                    normalized_weight = decision.weight / total_weight
                    weighted = loss * normalized_weight
                    chunk_loss = weighted if chunk_loss is None else chunk_loss + weighted
                    weighted_loss += float(loss.detach()) * normalized_weight
                    weighted_clip += float(clipped.detach()) * normalized_weight
                if chunk_loss is not None:
                    chunk_loss.backward()

        torch.nn.utils.clip_grad_norm_(
            [parameter for parameter in self.model.parameters() if parameter.requires_grad],
            self.config.max_grad_norm,
        )
        self.optimizer.step()

        previous_version = self.policy_version
        self.policy_version += 1
        checkpoint = self._checkpoint_path()
        result = {
            "schemaVersion": 1,
            "kind": "grpo_policy_update",
            "previousPolicyVersion": previous_version,
            "policyVersion": self.policy_version,
            "decisionCount": len(decisions),
            "skippedDecisionCount": skipped_count,
            "loss": weighted_loss,
            "clipFraction": weighted_clip,
            "checkpointPath": str(checkpoint),
        }
        try:
            self._save_checkpoint(request.update_id, result)
        except Exception as error:
            self.mark_fatal(
                f"checkpoint failed after optimizer update {request.update_id}; "
                "restart from the last durable checkpoint before retrying"
            )
            raise RuntimeError(self._fatal_error) from error
        return result

    def _prepare_decisions(
        self,
        decisions: list[UpdateDecision],
    ) -> tuple[list[PreparedDecision], int]:
        prepared: list[PreparedDecision] = []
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
                PreparedDecision(
                    prompt_ids=prompt_ids,
                    actions=decision.actions,
                    lease_turns=decision.lease_turns,
                    completion_token_ids=decision.completion_token_ids,
                    old_token_logprobs=decision.old_token_logprobs,
                    advantage=decision.advantage,
                    weight=decision.weight,
                    thinking_token_count=decision.thinking_token_count,
                    forced_thinking_suffix_token_count=(
                        decision.forced_thinking_suffix_token_count
                    ),
                )
            )
        if not prepared:
            raise ValueError(
                "GRPO update has no decisions within the training prompt limit "
                f"of {self.config.max_update_prompt_tokens} tokens"
            )
        return prepared, skipped_count

    def _decision_loss(
        self,
        decision: PreparedDecision,
    ) -> tuple[torch.Tensor, torch.Tensor]:
        choices = constrained_choices(self.tokenizer, decision.actions, decision.lease_turns)
        new_logprobs = constrained_completion_logprobs(
            self.model,
            decision.prompt_ids,
            decision.completion_token_ids,
            choices,
            self.config.temperature,
            decision.thinking_token_count,
            decision.forced_thinking_suffix_token_count,
        )
        old_logprobs = torch.tensor(
            decision.old_token_logprobs,
            dtype=new_logprobs.dtype,
            device=new_logprobs.device,
        )
        return clipped_grpo_loss(
            new_logprobs,
            old_logprobs,
            decision.advantage,
            self.config.clip_epsilon,
            decision.thinking_token_count,
            decision.forced_thinking_suffix_token_count,
        )

    def _checkpoint_path(self) -> Path:
        return self.config.output_dir / f"checkpoint-{self.policy_version:04d}"

    def _require_healthy(self) -> None:
        if self._fatal_error is not None:
            raise RuntimeError(self._fatal_error)

    def _save_checkpoint(
        self,
        update_id: str,
        update_result: dict[str, Any],
    ) -> None:
        if self.optimizer is None:
            raise RuntimeError("checkpoints require a trainable (bf16) deployment")
        checkpoint = self._checkpoint_path()
        staging = self.config.output_dir / f".{checkpoint.name}.{os.getpid()}.tmp"
        if checkpoint.exists():
            raise RuntimeError(f"checkpoint already exists: {checkpoint}")
        shutil.rmtree(staging, ignore_errors=True)
        staging.mkdir()
        try:
            self.model.save_pretrained(staging)
            torch.save(
                {
                    "optimizer": self.optimizer.state_dict(),
                    "policyVersion": self.policy_version,
                    "appliedUpdates": {
                        **self.applied_updates,
                        update_id: update_result,
                    },
                    "lastUpdateId": update_id,
                    "torchRng": torch.get_rng_state(),
                    "cudaRng": torch.cuda.get_rng_state_all(),
                },
                staging / "training_state.pt",
            )
            _write_json(
                staging / "grpo_config.json",
                {
                    "schemaVersion": 1,
                    "baseModel": self.config.model_name,
                    "modelFamily": self.family.name,
                    "reasoningStrength": self.config.reasoning_strength,
                    "initialization": "base_model",
                    "objective": {
                        "kind": "episodic_group_relative_policy_optimization",
                        "clipEpsilon": self.config.clip_epsilon,
                        "temperature": self.config.temperature,
                        "maxPromptTokens": self.config.max_prompt_tokens,
                        "maxUpdatePromptTokens": self.config.max_update_prompt_tokens,
                        "maxThinkingTokens": self.config.max_thinking_tokens,
                    },
                    "lora": {
                        "r": self.config.lora_r,
                        "alpha": self.config.lora_alpha,
                    },
                },
            )
            staging.rename(checkpoint)
        finally:
            shutil.rmtree(staging, ignore_errors=True)

    def _load_training_state(self, checkpoint: Path) -> None:
        config_path = checkpoint / "grpo_config.json"
        if config_path.is_file():
            recorded = json.loads(config_path.read_text())
            # A checkpoint sampled under one family/reasoning level is a
            # different policy under another; resuming across the mismatch
            # would silently change every logprob the update recomputes.
            for key, current in (
                ("baseModel", self.config.model_name),
                ("modelFamily", self.family.name),
                ("reasoningStrength", self.config.reasoning_strength),
            ):
                if key in recorded and recorded[key] != current:
                    raise ValueError(
                        f"checkpoint {checkpoint} was trained with {key}="
                        f"{recorded[key]!r}, but this runtime is configured"
                        f" with {current!r}"
                    )
        state = torch.load(
            checkpoint / "training_state.pt",
            map_location="cpu",
            weights_only=False,
        )
        if self.optimizer is not None:
            self.optimizer.load_state_dict(state["optimizer"])
        self.policy_version = int(state["policyVersion"])
        self.applied_updates = dict(state.get("appliedUpdates", {}))
        torch.set_rng_state(state["torchRng"])
        # A checkpoint from an N-GPU trainer can restore onto fewer devices
        # (e.g. quantized single-GPU serving); extra per-device states are
        # irrelevant there because sampling seeds per request.
        torch.cuda.set_rng_state_all(state["cudaRng"][: torch.cuda.device_count()])


def _pack_decision_chunks(
    ordered: list[PreparedDecision],
    max_count: int,
    token_budget: int,
) -> list[list[PreparedDecision]]:
    """Greedy chunks bounded by decision count and, when set, total tokens.

    The token budget keeps activation memory bounded when length-sorted long
    decisions land in the same chunk; a decision larger than the budget still
    runs alone rather than being dropped.
    """
    chunks: list[list[PreparedDecision]] = []
    current: list[PreparedDecision] = []
    current_tokens = 0
    for decision in ordered:
        tokens = len(decision.prompt_ids) + len(decision.completion_token_ids)
        over_budget = token_budget > 0 and current and current_tokens + tokens > token_budget
        if len(current) >= max_count or over_budget:
            chunks.append(current)
            current = []
            current_tokens = 0
        current.append(decision)
        current_tokens += tokens
    if current:
        chunks.append(current)
    return chunks


def optimizer_for(model: Any, learning_rate: float) -> torch.optim.Optimizer:
    parameters = [parameter for parameter in model.parameters() if parameter.requires_grad]
    try:
        from bitsandbytes.optim import PagedAdamW8bit

        return PagedAdamW8bit(
            parameters,
            lr=learning_rate,
            betas=(0.9, 0.999),
            weight_decay=0.01,
        )
    except ImportError:
        return torch.optim.AdamW(
            parameters,
            lr=learning_rate,
            betas=(0.9, 0.999),
            weight_decay=0.01,
        )


def _write_json(path: Path, value: Any) -> None:
    path.write_text(json.dumps(value, indent=2) + "\n")
