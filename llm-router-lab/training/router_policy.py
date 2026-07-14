"""Shared mechanics for full-trace offline router policy training and evaluation."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any

import torch
from peft import LoraConfig, PeftModel, get_peft_model
from torch import nn
from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig


def read_jsonl(path: str | Path) -> list[dict[str, Any]]:
    with Path(path).open() as source:
        return [json.loads(line) for line in source if line.strip()]


def prompt_token_ids(tokenizer: Any, row: dict[str, Any]) -> list[int]:
    kwargs = {
        "tokenize": True,
        "add_generation_prompt": True,
        "enable_thinking": False,
    }
    try:
        result = tokenizer.apply_chat_template(row["messages"], **kwargs)
    except TypeError:
        kwargs.pop("enable_thinking")
        result = tokenizer.apply_chat_template(row["messages"], **kwargs)
    # Transformers 5 BatchEncoding is dict-like but does not register as a
    # collections.abc.Mapping in every supported version.
    if hasattr(result, "keys") and "input_ids" in result:
        result = result["input_ids"]
    if isinstance(result, torch.Tensor):
        result = result.tolist()
    if result and isinstance(result[0], list):
        result = result[0]
    return list(result)


def audit_lengths(
    tokenizer: Any,
    rows: list[dict[str, Any]],
    max_length: int,
    max_overlength_fraction: float,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    lengths: list[int] = []
    rejected: list[dict[str, Any]] = []
    accepted: list[dict[str, Any]] = []
    for row in rows:
        length = len(prompt_token_ids(tokenizer, row))
        lengths.append(length)
        if length > max_length:
            rejected.append(
                {
                    "decisionId": row["meta"]["decisionId"],
                    "variant": row["meta"]["variant"],
                    "tokens": length,
                }
            )
        else:
            accepted.append(row)
    fraction = len(rejected) / len(rows) if rows else 0.0
    sorted_lengths = sorted(lengths)

    def percentile(value: float) -> int:
        if not sorted_lengths:
            return 0
        return sorted_lengths[min(len(sorted_lengths) - 1, int(value * len(sorted_lengths)))]

    report = {
        "rows": len(rows),
        "accepted": len(accepted),
        "rejected": len(rejected),
        "overlengthFraction": fraction,
        "maxLength": max_length,
        "tokenLengths": {
            "min": sorted_lengths[0] if sorted_lengths else 0,
            "p50": percentile(0.5),
            "p95": percentile(0.95),
            "p99": percentile(0.99),
            "max": sorted_lengths[-1] if sorted_lengths else 0,
        },
        "rejectedRows": rejected,
    }
    if fraction > max_overlength_fraction:
        raise ValueError(
            f"{len(rejected)}/{len(rows)} rows ({fraction:.1%}) exceed {max_length} tokens; "
            f"limit is {max_overlength_fraction:.1%}"
        )
    return accepted, report


class PolicyHead(nn.Module):
    def __init__(self, hidden_size: int, action_count: int) -> None:
        super().__init__()
        self.projection = nn.Linear(hidden_size, action_count, dtype=torch.float32)
        nn.init.normal_(self.projection.weight, mean=0.0, std=0.02)
        nn.init.zeros_(self.projection.bias)

    def forward(self, hidden: torch.Tensor) -> torch.Tensor:
        return self.projection(hidden.float())


def load_backbone(
    model_name: str,
    adapter: str | None,
    trainable: bool,
    lora_r: int = 32,
    lora_alpha: int = 64,
) -> tuple[Any, Any, nn.Module]:
    tokenizer = AutoTokenizer.from_pretrained(model_name)
    base = AutoModelForCausalLM.from_pretrained(
        model_name,
        dtype=torch.bfloat16,
        device_map="auto",
        quantization_config=BitsAndBytesConfig(
            load_in_4bit=True,
            bnb_4bit_quant_type="nf4",
            bnb_4bit_compute_dtype=torch.bfloat16,
            bnb_4bit_use_double_quant=True,
        ),
    )
    if adapter:
        model = PeftModel.from_pretrained(base, adapter, is_trainable=trainable)
    elif trainable:
        model = get_peft_model(
            base,
            LoraConfig(
                r=lora_r,
                lora_alpha=lora_alpha,
                lora_dropout=0.05,
                bias="none",
                task_type="CAUSAL_LM",
                target_modules="all-linear",
            ),
        )
    else:
        model = base
    model.config.use_cache = False
    if hasattr(model.config, "router_aux_loss_coef"):
        model.config.router_aux_loss_coef = 0.0
    if trainable:
        model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant": False})
        model.enable_input_require_grads()
    backbone = model.get_base_model().model if isinstance(model, PeftModel) else model.model
    return tokenizer, model, backbone


def action_space(rows: list[dict[str, Any]]) -> list[str]:
    cost_by_action: dict[str, int] = {}
    for row in rows:
        for outcome in row["outcomes"]:
            action = outcome["modelId"]
            cost = int(outcome["costRung"])
            existing = cost_by_action.get(action)
            if existing is not None and existing != cost:
                raise ValueError(f"action {action} has conflicting cost rungs {existing} and {cost}")
            cost_by_action[action] = cost
    if not cost_by_action:
        raise ValueError("dataset has no actions")
    return sorted(cost_by_action, key=lambda action: (cost_by_action[action], action))


def row_tensors(
    row: dict[str, Any],
    actions: list[str],
    device: torch.device,
) -> tuple[torch.Tensor, torch.Tensor, int | None]:
    by_model = {outcome["modelId"]: outcome for outcome in row["outcomes"]}
    if len(by_model) < 2:
        raise ValueError(f"{row['meta']['decisionId']} offers fewer than two actions")
    missing_rewards = [action for action, outcome in by_model.items() if "reward" not in outcome]
    if missing_rewards:
        raise ValueError(f"{row['meta']['decisionId']} has actions without rewards: {missing_rewards}")
    offered = torch.tensor([action in by_model for action in actions], dtype=torch.bool, device=device)
    rewards = torch.tensor(
        [float(by_model[action]["reward"]) if action in by_model else 0.0 for action in actions],
        dtype=torch.float32,
        device=device,
    )
    reference = row["meta"].get("referenceLabel")
    reference_index = actions.index(reference) if reference in actions else None
    return offered, rewards, reference_index


def policy_loss(
    logits: torch.Tensor,
    rewards: torch.Tensor,
    offered: torch.Tensor,
    reference_index: int | None,
    reference_coef: float,
    entropy_coef: float,
    reference_smoothing: float = 0.1,
) -> tuple[torch.Tensor, dict[str, torch.Tensor]]:
    masked_logits = logits.masked_fill(~offered, -torch.inf)
    log_probs = torch.log_softmax(masked_logits, dim=-1)
    probs = torch.softmax(masked_logits, dim=-1)
    expected_reward = torch.sum(probs * rewards)
    entropy = -torch.sum(probs[offered] * log_probs[offered])
    reference_kl = torch.zeros((), dtype=logits.dtype, device=logits.device)
    if reference_index is not None:
        offered_count = int(offered.sum().item())
        target = torch.zeros_like(probs)
        if offered_count == 1:
            target[reference_index] = 1.0
        else:
            target[offered] = reference_smoothing / (offered_count - 1)
            target[reference_index] = 1.0 - reference_smoothing
        positive = target > 0
        reference_kl = torch.sum(target[positive] * (torch.log(target[positive]) - log_probs[positive]))
    loss = -expected_reward + reference_coef * reference_kl - entropy_coef * entropy
    return loss, {
        "expected_reward": expected_reward.detach(),
        "reference_kl": reference_kl.detach(),
        "entropy": entropy.detach(),
    }


def policy_logits(
    tokenizer: Any,
    backbone: nn.Module,
    head: PolicyHead,
    row: dict[str, Any],
    device: torch.device,
) -> torch.Tensor:
    ids = prompt_token_ids(tokenizer, row)
    input_ids = torch.tensor([ids], dtype=torch.long, device=device)
    attention_mask = torch.ones_like(input_ids)
    output = backbone(input_ids=input_ids, attention_mask=attention_mask, use_cache=False, return_dict=True)
    return head(output.last_hidden_state[:, -1, :]).squeeze(0)


def evaluate_rows(
    tokenizer: Any,
    backbone: nn.Module,
    head: PolicyHead,
    rows: list[dict[str, Any]],
    actions: list[str],
    device: torch.device,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    counts: Counter[str] = Counter()
    sums: Counter[str] = Counter()
    histogram: Counter[str] = Counter()
    predictions: list[dict[str, Any]] = []
    head.eval()
    with torch.no_grad():
        for index, row in enumerate(rows):
            logits = policy_logits(tokenizer, backbone, head, row, device)
            offered, _, _ = row_tensors(row, actions, device)
            choice_index = int(logits.masked_fill(~offered, -torch.inf).argmax().item())
            chosen = actions[choice_index]
            outcome = next(item for item in row["outcomes"] if item["modelId"] == chosen)
            hard = bool(row["meta"]["hard"] and not row["meta"]["forced"])
            forced = bool(row["meta"]["forced"])
            conservative_pass = outcome["passes"] == outcome["attempts"]
            expected_pass = float(outcome["passRate"])
            exact = chosen == row["meta"].get("referenceLabel")
            counts["n"] += 1
            counts["conservative_pass"] += conservative_pass
            counts["exact"] += exact
            counts["hard_n"] += hard
            counts["hard_pass"] += hard and conservative_pass
            counts["forced_n"] += forced
            sums["expected_pass"] += expected_pass
            sums["cost"] += float(outcome["costRung"])
            histogram[chosen] += 1
            predictions.append(
                {
                    "rowIndex": index,
                    "decisionId": row["meta"]["decisionId"],
                    "predicted": chosen,
                    "referenceLabel": row["meta"].get("referenceLabel"),
                    "hard": hard,
                    "forced": forced,
                    "passRate": expected_pass,
                    "conservativePass": conservative_pass,
                    "costRung": outcome["costRung"],
                }
            )
    n = counts["n"]
    metrics = {
        "rows": n,
        "expectedPassRate": sums["expected_pass"] / n,
        "conservativePassRate": counts["conservative_pass"] / n,
        "exactReferenceRate": counts["exact"] / n,
        "averageCost": sums["cost"] / n,
        "hard": {
            "rows": counts["hard_n"],
            "conservativePassRate": counts["hard_pass"] / counts["hard_n"] if counts["hard_n"] else None,
        },
        "forcedRows": counts["forced_n"],
        "predictionHistogram": dict(histogram),
    }
    return metrics, predictions


def write_json(path: str | Path, value: Any) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(value, indent=2) + "\n")


def write_jsonl(path: str | Path, rows: list[dict[str, Any]]) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("".join(json.dumps(row) + "\n" for row in rows))
