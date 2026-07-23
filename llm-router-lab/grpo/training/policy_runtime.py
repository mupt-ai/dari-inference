"""In-process GRPO policy lifecycle: sample, update, and checkpoint."""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import os
import shutil
import threading
from typing import Any

import torch

from policy_requests import SampleRequest, UpdateDecision, UpdateRequest
from router_grpo import (
    batched_constrained_completion_logprobs,
    clipped_grpo_loss,
    constrained_choices,
    constrained_completion_logprobs,
    prompt_token_ids,
    sample_constrained_action,
)
from router_model import load_router_model


@dataclass(frozen=True)
class GrpoPolicyConfig:
    output_dir: Path
    model_name: str = "Qwen/Qwen3.6-35B-A3B"
    resume_checkpoint: Path | None = None
    learning_rate: float = 1e-5
    lora_r: int = 32
    lora_alpha: int = 64
    clip_epsilon: float = 0.2
    temperature: float = 1.0
    max_prompt_tokens: int = 32_768
    update_batch_size: int = 1
    update_batch_token_budget: int = 0
    max_update_prompt_tokens: int = 16_384
    max_grad_norm: float = 1.0
    seed: int = 7


@dataclass(frozen=True)
class PreparedDecision:
    prompt_ids: list[int]
    actions: list[str]
    completion_token_ids: list[int]
    old_token_logprobs: list[float]
    advantage: float
    weight: float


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
        self.tokenizer, self.model = load_router_model(
            config.model_name,
            adapter,
            trainable=True,
            lora_r=config.lora_r,
            lora_alpha=config.lora_alpha,
        )
        self.optimizer = optimizer_for(self.model, config.learning_rate)
        self.policy_version = 0
        self.applied_updates: dict[str, dict[str, Any]] = {}
        self._fatal_error: str | None = None
        if config.resume_checkpoint is not None:
            self._load_training_state(config.resume_checkpoint)
        self._lock = threading.Lock()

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
        with self._lock:
            self._require_healthy()
            self.model.eval()
            sampled = sample_constrained_action(
                self.model,
                self.tokenizer,
                request.messages,
                request.actions,
                request.seed,
                self.config.temperature,
                self.config.max_prompt_tokens,
            )
            return {
                "schemaVersion": 1,
                "kind": "grpo_policy_sample",
                "completion": sampled.completion,
                "completionTokenIds": sampled.completion_token_ids,
                "tokenLogprobs": sampled.token_logprobs,
                "policyVersion": self.policy_version,
            }

    def update(self, request: UpdateRequest) -> dict[str, Any]:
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
            try:
                result = self._apply_update(request)
            except Exception:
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
                        (
                            decision.prompt_ids,
                            decision.completion_token_ids,
                            constrained_choices(self.tokenizer, decision.actions),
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
            prompt_ids = prompt_token_ids(self.tokenizer, decision.messages)
            if len(prompt_ids) > self.config.max_update_prompt_tokens:
                skipped_count += 1
                continue
            prepared.append(
                PreparedDecision(
                    prompt_ids=prompt_ids,
                    actions=decision.actions,
                    completion_token_ids=decision.completion_token_ids,
                    old_token_logprobs=decision.old_token_logprobs,
                    advantage=decision.advantage,
                    weight=decision.weight,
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
        choices = constrained_choices(self.tokenizer, decision.actions)
        new_logprobs = constrained_completion_logprobs(
            self.model,
            decision.prompt_ids,
            decision.completion_token_ids,
            choices,
            self.config.temperature,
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
                    "initialization": "base_model",
                    "objective": {
                        "kind": "episodic_group_relative_policy_optimization",
                        "clipEpsilon": self.config.clip_epsilon,
                        "temperature": self.config.temperature,
                        "maxPromptTokens": self.config.max_prompt_tokens,
                        "maxUpdatePromptTokens": self.config.max_update_prompt_tokens,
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
        state = torch.load(
            checkpoint / "training_state.pt",
            map_location="cpu",
            weights_only=False,
        )
        self.optimizer.load_state_dict(state["optimizer"])
        self.policy_version = int(state["policyVersion"])
        self.applied_updates = dict(state.get("appliedUpdates", {}))
        torch.set_rng_state(state["torchRng"])
        torch.cuda.set_rng_state_all(state["cudaRng"])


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
