"""Serve a base-initialized, JSON-constrained router policy and episodic GRPO updates."""

from __future__ import annotations

import argparse
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import math
import os
from pathlib import Path
import shutil
import threading
from typing import Any

import torch

from router_grpo import (
    clipped_grpo_loss,
    constrained_choices,
    constrained_completion_logprobs,
    prompt_token_ids,
    sample_constrained_action,
)
from router_policy import load_backbone, write_json


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True)
    parser.add_argument("--model", default="Qwen/Qwen3.6-35B-A3B")
    parser.add_argument("--resume-from-checkpoint", default=None)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--lr", type=float, default=1e-5)
    parser.add_argument("--lora-r", type=int, default=32)
    parser.add_argument("--lora-alpha", type=int, default=64)
    parser.add_argument("--clip-epsilon", type=float, default=0.2)
    parser.add_argument("--temperature", type=float, default=1.0)
    parser.add_argument("--max-prompt-tokens", type=int, default=32768)
    parser.add_argument("--max-update-prompt-tokens", type=int, default=16384)
    parser.add_argument("--max-grad-norm", type=float, default=1.0)
    parser.add_argument("--seed", type=int, default=7)
    return parser.parse_args()


class GrpoPolicyRuntime:
    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        self.out = Path(args.out)
        self.out.mkdir(parents=True, exist_ok=True)
        torch.manual_seed(args.seed)
        torch.cuda.manual_seed_all(args.seed)
        torch.backends.cuda.matmul.allow_tf32 = True
        self.tokenizer, self.model, _ = load_backbone(
            args.model,
            args.resume_from_checkpoint,
            trainable=True,
            lora_r=args.lora_r,
            lora_alpha=args.lora_alpha,
        )
        self.optimizer = optimizer_for(self.model, args.lr)
        self.policy_version = 0
        self.applied_updates: dict[str, dict[str, Any]] = {}
        self.fatal_error: str | None = None
        if args.resume_from_checkpoint:
            self._load_training_state(Path(args.resume_from_checkpoint))
        self.lock = threading.Lock()

    def health(self) -> dict[str, Any]:
        last_applied = next(reversed(self.applied_updates.items()), None)
        return {
            "schemaVersion": 1,
            "kind": "grpo_policy_health",
            "model": self.args.model,
            "initialization": "base_model" if not self.args.resume_from_checkpoint else "resumed_checkpoint",
            "policyVersion": self.policy_version,
            "appliedUpdateCount": len(self.applied_updates),
            "lastAppliedUpdate": (
                None
                if last_applied is None
                else {"updateId": last_applied[0], "result": last_applied[1]}
            ),
            "maxPromptTokens": self.args.max_prompt_tokens,
            "maxUpdatePromptTokens": self.args.max_update_prompt_tokens,
            "healthy": self.fatal_error is None,
            "error": self.fatal_error,
        }

    def sample(self, body: dict[str, Any]) -> dict[str, Any]:
        messages = required_messages(body.get("messages"))
        actions = required_actions(body.get("actions"))
        seed = required_non_negative_integer(body.get("seed"), "seed")
        with self.lock:
            self._require_healthy()
            self.model.eval()
            sampled = sample_constrained_action(
                self.model,
                self.tokenizer,
                messages,
                actions,
                seed,
                self.args.temperature,
                self.args.max_prompt_tokens,
            )
            return {
                "schemaVersion": 1,
                "kind": "grpo_policy_sample",
                "completion": sampled.completion,
                "completionTokenIds": sampled.completion_token_ids,
                "tokenLogprobs": sampled.token_logprobs,
                "policyVersion": self.policy_version,
            }

    def update(self, body: dict[str, Any]) -> dict[str, Any]:
        update_id = required_string(body.get("updateId"), "updateId")
        requested_version = required_non_negative_integer(body.get("policyVersion"), "policyVersion")
        decisions = body.get("decisions")
        if not isinstance(decisions, list) or not decisions:
            raise ValueError("decisions must be a non-empty list")
        with self.lock:
            self._require_healthy()
            applied = self.applied_updates.get(update_id)
            if applied is not None:
                return applied
            if requested_version != self.policy_version:
                raise ValueError(
                    f"policy version mismatch for {update_id}: requested {requested_version}, current {self.policy_version}"
                )
            try:
                result = self._apply_update(update_id, decisions)
            except Exception:
                self.optimizer.zero_grad(set_to_none=True)
                self.model.eval()
                if torch.cuda.is_available():
                    torch.cuda.empty_cache()
                raise
            self.applied_updates[update_id] = result
            return result

    def _apply_update(self, update_id: str, decisions: list[dict[str, Any]]) -> dict[str, Any]:
        prepared: list[tuple[list[int], list[str], list[int], list[float], float, float]] = []
        skipped_decisions = 0
        for decision in decisions:
            messages = required_messages(decision.get("messages"))
            actions = required_actions(decision.get("actions"))
            completion_ids = required_integer_list(
                decision.get("completionTokenIds"), "completionTokenIds"
            )
            old_logprobs = required_number_list(
                decision.get("oldTokenLogprobs"), "oldTokenLogprobs"
            )
            if len(completion_ids) != len(old_logprobs):
                raise ValueError("completionTokenIds and oldTokenLogprobs lengths differ")
            advantage = required_finite_number(decision.get("advantage"), "advantage")
            weight = required_weight(decision.get("weight"))
            prompt_ids = prompt_token_ids(self.tokenizer, messages)
            if len(prompt_ids) > self.args.max_update_prompt_tokens:
                skipped_decisions += 1
                continue
            prepared.append(
                (prompt_ids, actions, completion_ids, old_logprobs, advantage, weight)
            )
        if not prepared:
            raise ValueError(
                "GRPO update has no decisions within the training prompt limit "
                f"of {self.args.max_update_prompt_tokens} tokens"
            )
        total_weight = sum(decision[-1] for decision in prepared)
        if total_weight <= 0:
            raise ValueError("GRPO update decision weights must sum to a positive value")
        self.model.train()
        self.optimizer.zero_grad(set_to_none=True)
        weighted_loss = 0.0
        weighted_clip = 0.0
        for prompt_ids, actions, completion_ids, old_logprobs, advantage, weight in prepared:
            choices = constrained_choices(self.tokenizer, actions)
            new_logprobs = constrained_completion_logprobs(
                self.model,
                prompt_ids,
                completion_ids,
                choices,
                self.args.temperature,
            )
            old_tensor = torch.tensor(
                old_logprobs,
                dtype=new_logprobs.dtype,
                device=new_logprobs.device,
            )
            loss, clipped = clipped_grpo_loss(
                new_logprobs,
                old_tensor,
                advantage,
                self.args.clip_epsilon,
            )
            normalized_weight = weight / total_weight
            (loss * normalized_weight).backward()
            weighted_loss += float(loss.detach()) * normalized_weight
            weighted_clip += float(clipped.detach()) * normalized_weight
        torch.nn.utils.clip_grad_norm_(
            [parameter for parameter in self.model.parameters() if parameter.requires_grad],
            self.args.max_grad_norm,
        )
        self.optimizer.step()
        previous_version = self.policy_version
        self.policy_version += 1
        checkpoint = self.out / f"checkpoint-{self.policy_version:04d}"
        result = {
            "schemaVersion": 1,
            "kind": "grpo_policy_update",
            "previousPolicyVersion": previous_version,
            "policyVersion": self.policy_version,
            "decisionCount": len(prepared),
            "skippedDecisionCount": skipped_decisions,
            "loss": weighted_loss,
            "clipFraction": weighted_clip,
            "checkpointPath": str(checkpoint),
        }
        try:
            self._save_checkpoint(update_id, result)
        except Exception as error:
            self.fatal_error = (
                f"checkpoint failed after optimizer update {update_id}; "
                "restart from the last durable checkpoint before retrying"
            )
            raise RuntimeError(self.fatal_error) from error
        return result

    def _require_healthy(self) -> None:
        if self.fatal_error is not None:
            raise RuntimeError(self.fatal_error)

    def _save_checkpoint(self, update_id: str, update_result: dict[str, Any]) -> Path:
        checkpoint = self.out / f"checkpoint-{self.policy_version:04d}"
        staging = self.out / f".{checkpoint.name}.{os.getpid()}.tmp"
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
            write_json(
                staging / "grpo_config.json",
                {
                    "schemaVersion": 1,
                    "baseModel": self.args.model,
                    "initialization": "base_model",
                    "objective": {
                        "kind": "episodic_group_relative_policy_optimization",
                        "clipEpsilon": self.args.clip_epsilon,
                        "temperature": self.args.temperature,
                        "maxPromptTokens": self.args.max_prompt_tokens,
                        "maxUpdatePromptTokens": self.args.max_update_prompt_tokens,
                    },
                    "lora": {"r": self.args.lora_r, "alpha": self.args.lora_alpha},
                },
            )
            staging.rename(checkpoint)
        finally:
            shutil.rmtree(staging, ignore_errors=True)
        return checkpoint

    def _load_training_state(self, checkpoint: Path) -> None:
        state = torch.load(checkpoint / "training_state.pt", map_location="cpu", weights_only=False)
        self.optimizer.load_state_dict(state["optimizer"])
        self.policy_version = int(state["policyVersion"])
        self.applied_updates = dict(state.get("appliedUpdates", {}))
        torch.set_rng_state(state["torchRng"])
        torch.cuda.set_rng_state_all(state["cudaRng"])


def optimizer_for(model: Any, learning_rate: float) -> torch.optim.Optimizer:
    parameters = [parameter for parameter in model.parameters() if parameter.requires_grad]
    try:
        from bitsandbytes.optim import PagedAdamW8bit

        return PagedAdamW8bit(parameters, lr=learning_rate, betas=(0.9, 0.999), weight_decay=0.01)
    except ImportError:
        return torch.optim.AdamW(parameters, lr=learning_rate, betas=(0.9, 0.999), weight_decay=0.01)


class PolicyHandler(BaseHTTPRequestHandler):
    runtime: GrpoPolicyRuntime
    max_body_bytes = 256 * 1024 * 1024

    def do_POST(self) -> None:
        try:
            body = self._read_json()
            if self.path == "/health":
                response = self.runtime.health()
            elif self.path == "/sample":
                response = self.runtime.sample(body)
            elif self.path == "/update":
                response = self.runtime.update(body)
            else:
                self._write_json(404, {"error": "not found"})
                return
            self._write_json(200, response)
        except (ValueError, KeyError, TypeError) as error:
            self._write_json(400, {"error": str(error)})
        except Exception as error:
            self._write_json(500, {"error": f"{type(error).__name__}: {error}"})

    def log_message(self, format: str, *args: Any) -> None:
        print(f"policy-server {self.address_string()} {format % args}", flush=True)

    def _read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("content-length", "0"))
        if length < 0 or length > self.max_body_bytes:
            raise ValueError("request body is too large")
        parsed = json.loads(self.rfile.read(length)) if length else {}
        if not isinstance(parsed, dict):
            raise ValueError("request body must be a JSON object")
        return parsed

    def _write_json(self, status: int, value: dict[str, Any]) -> None:
        encoded = json.dumps(value, separators=(",", ":")).encode("utf8")
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)


def required_messages(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list) or not value or any(not isinstance(entry, dict) for entry in value):
        raise ValueError("messages must be a non-empty list of objects")
    return value


def required_actions(value: Any) -> list[str]:
    if not isinstance(value, list) or len(value) < 2 or any(not isinstance(entry, str) for entry in value):
        raise ValueError("actions must be a list of at least two strings")
    if len(set(value)) != len(value):
        raise ValueError("actions must be unique")
    return value


def required_string(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{label} must be a non-empty string")
    return value


def required_non_negative_integer(value: Any, label: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise ValueError(f"{label} must be a non-negative integer")
    return value


def required_integer_list(value: Any, label: str) -> list[int]:
    if not isinstance(value, list) or not value or any(not isinstance(entry, int) or isinstance(entry, bool) or entry < 0 for entry in value):
        raise ValueError(f"{label} must be a non-empty list of non-negative integers")
    return value


def required_number_list(value: Any, label: str) -> list[float]:
    if not isinstance(value, list) or not value or any(not isinstance(entry, (int, float)) or isinstance(entry, bool) or not math.isfinite(entry) for entry in value):
        raise ValueError(f"{label} must be a non-empty list of finite numbers")
    return [float(entry) for entry in value]


def required_finite_number(value: Any, label: str) -> float:
    if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value):
        raise ValueError(f"{label} must be finite")
    return float(value)


def required_weight(value: Any) -> float:
    weight = required_finite_number(value, "weight")
    if weight <= 0:
        raise ValueError("weight must be positive")
    return weight


def main() -> None:
    args = parse_args()
    if not torch.cuda.is_available():
        raise SystemExit("GRPO policy serving requires CUDA")
    runtime = GrpoPolicyRuntime(args)
    PolicyHandler.runtime = runtime
    server = HTTPServer((args.host, args.port), PolicyHandler)
    print(
        json.dumps(
            {
                "kind": "grpo_policy_server_started",
                "host": args.host,
                "port": args.port,
                **runtime.health(),
            }
        ),
        flush=True,
    )
    server.serve_forever()


if __name__ == "__main__":
    main()
