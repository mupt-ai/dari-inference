"""Shared data, model, loss, and evaluation helpers for router action DPO."""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from pathlib import Path
from typing import Any

import torch
import torch.nn.functional as F
from peft import PeftModel
from torch import nn
from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig


def read_jsonl(path: str | Path) -> list[dict[str, Any]]:
    with Path(path).open() as source:
        return [json.loads(line) for line in source if line.strip()]


def prompt_token_ids(tokenizer: Any, row: dict[str, Any]) -> list[int]:
    kwargs = {"tokenize": True, "add_generation_prompt": True, "enable_thinking": False}
    try:
        result = tokenizer.apply_chat_template(row["messages"], **kwargs)
    except TypeError:
        kwargs.pop("enable_thinking")
        result = tokenizer.apply_chat_template(row["messages"], **kwargs)
    if hasattr(result, "keys") and "input_ids" in result:
        result = result["input_ids"]
    if isinstance(result, torch.Tensor):
        result = result.tolist()
    if result and isinstance(result[0], list):
        result = result[0]
    return list(result)


def audit_lengths(tokenizer: Any, rows: list[dict[str, Any]], max_length: int) -> dict[str, Any]:
    lengths = [len(prompt_token_ids(tokenizer, row)) for row in rows]
    rejected = [
        {"decisionId": row["meta"]["decisionId"], "tokens": length}
        for row, length in zip(rows, lengths, strict=True)
        if length > max_length
    ]
    sorted_lengths = sorted(lengths)

    def percentile(fraction: float) -> int:
        if not sorted_lengths:
            return 0
        return sorted_lengths[min(len(sorted_lengths) - 1, int(fraction * len(sorted_lengths)))]

    report = {
        "rows": len(rows),
        "maxLength": max_length,
        "rejected": len(rejected),
        "tokenLengths": {
            "min": sorted_lengths[0] if sorted_lengths else 0,
            "p50": percentile(0.5),
            "p95": percentile(0.95),
            "p99": percentile(0.99),
            "max": sorted_lengths[-1] if sorted_lengths else 0,
        },
        "rejectedRows": rejected,
    }
    if rejected:
        raise ValueError(
            f"{len(rejected)}/{len(rows)} rows exceed {max_length} tokens; "
            f"first: {rejected[:3]}"
        )
    return report


class PolicyHead(nn.Module):
    def __init__(self, hidden_size: int, action_count: int) -> None:
        super().__init__()
        self.projection = nn.Linear(hidden_size, action_count, dtype=torch.float32)
        nn.init.normal_(self.projection.weight, mean=0.0, std=0.02)
        nn.init.zeros_(self.projection.bias)

    def forward(self, features: torch.Tensor) -> torch.Tensor:
        return self.projection(features.float())


def load_frozen_policy(model_name: str, adapter: str) -> tuple[Any, PeftModel]:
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
    model = PeftModel.from_pretrained(base, adapter, is_trainable=False)
    model.config.use_cache = False
    if hasattr(model.config, "router_aux_loss_coef"):
        model.config.router_aux_loss_coef = 0.0
    model.eval()
    return tokenizer, model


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


def dataset_fingerprint(rows: list[dict[str, Any]]) -> str:
    payload = json.dumps(
        [{"decisionId": row["meta"]["decisionId"], "messages": row["messages"]} for row in rows],
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode()).hexdigest()


def encode_features(
    tokenizer: Any,
    model: PeftModel,
    rows: list[dict[str, Any]],
    device: torch.device,
) -> torch.Tensor:
    features: list[torch.Tensor] = []
    latest_feature: torch.Tensor | None = None

    def capture_last_hidden(_module: nn.Module, _inputs: Any, output: Any) -> None:
        nonlocal latest_feature
        latest_feature = output.last_hidden_state[0, -1, :].float().cpu()

    transformer = model.get_base_model().model
    hook = transformer.register_forward_hook(capture_last_hidden)
    with torch.inference_mode():
        try:
            for index, row in enumerate(rows):
                latest_feature = None
                ids = prompt_token_ids(tokenizer, row)
                input_ids = torch.tensor([ids], dtype=torch.long, device=device)
                model(
                    input_ids=input_ids,
                    attention_mask=torch.ones_like(input_ids),
                    use_cache=False,
                    return_dict=True,
                    logits_to_keep=1,
                )
                if latest_feature is None:
                    raise RuntimeError("failed to capture the adapter-backed final hidden state")
                features.append(latest_feature)
                if (index + 1) % 10 == 0:
                    print(f"encoded {index + 1}/{len(rows)}", flush=True)
        finally:
            hook.remove()
    return torch.stack(features)


def load_or_encode_features(
    cache_path: Path,
    tokenizer: Any,
    model: PeftModel,
    rows: list[dict[str, Any]],
    device: torch.device,
) -> torch.Tensor:
    fingerprint = dataset_fingerprint(rows)
    if cache_path.exists():
        cached = torch.load(cache_path, map_location="cpu", weights_only=False)
        if cached.get("fingerprint") == fingerprint:
            return cached["features"]
    features = encode_features(tokenizer, model, rows, device)
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    torch.save({"fingerprint": fingerprint, "features": features}, cache_path)
    return features


def dpo_row_loss(
    logits: torch.Tensor,
    reference_logits: torch.Tensor,
    preferences: list[dict[str, Any]],
    actions: list[str],
    offered_actions: list[str],
    beta: float,
) -> tuple[torch.Tensor, dict[str, float]]:
    masked_logits = mask_action_logits(logits, actions, offered_actions)
    masked_reference = mask_action_logits(reference_logits, actions, offered_actions)
    log_probs = torch.log_softmax(masked_logits, dim=-1)
    reference_log_probs = torch.log_softmax(masked_reference, dim=-1)
    loss = torch.zeros((), device=logits.device)
    weighted_correct = 0.0
    total_weight = 0.0
    weighted_margin = 0.0
    for preference in preferences:
        chosen = actions.index(preference["chosenModelId"])
        rejected = actions.index(preference["rejectedModelId"])
        policy_margin = log_probs[chosen] - log_probs[rejected]
        reference_margin = reference_log_probs[chosen] - reference_log_probs[rejected]
        advantage = policy_margin - reference_margin
        weight = float(preference["weight"])
        loss = loss - weight * F.logsigmoid(beta * advantage)
        total_weight += weight
        weighted_correct += weight * float(policy_margin.detach() > 0)
        weighted_margin += weight * float(policy_margin.detach())
    return loss, {
        "weight": total_weight,
        "accuracy": weighted_correct / total_weight if total_weight else 0.0,
        "margin": weighted_margin / total_weight if total_weight else 0.0,
    }


def mask_action_logits(
    logits: torch.Tensor,
    actions: list[str],
    offered_actions: list[str],
) -> torch.Tensor:
    if not offered_actions:
        raise ValueError("row offers no actions")
    unknown = sorted(set(offered_actions) - set(actions))
    if unknown:
        raise ValueError(f"row contains unknown actions: {unknown}")
    mask = torch.tensor(
        [action in offered_actions for action in actions],
        dtype=torch.bool,
        device=logits.device,
    )
    return logits.masked_fill(~mask, -torch.inf)


def evaluate_features(
    rows: list[dict[str, Any]],
    features: torch.Tensor,
    head: PolicyHead,
    actions: list[str],
    device: torch.device,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    counts: Counter[str] = Counter()
    sums: Counter[str] = Counter()
    prediction_histogram: Counter[str] = Counter()
    cost_histogram: Counter[int] = Counter()
    predictions: list[dict[str, Any]] = []
    head.eval()
    with torch.no_grad():
        logits = head(features.to(device))
        for index, row in enumerate(rows):
            offered = [outcome["modelId"] for outcome in row["outcomes"]]
            choice = int(mask_action_logits(logits[index], actions, offered).argmax().item())
            selected = actions[choice]
            outcome = next(item for item in row["outcomes"] if item["modelId"] == selected)
            conservative_pass = outcome["passes"] > 0 and outcome["passes"] == outcome["attempts"]
            hard = bool(row["meta"]["hard"] and not row["meta"]["forced"])
            counts["n"] += 1
            counts["pass"] += conservative_pass
            counts["hard_n"] += hard
            counts["hard_pass"] += hard and conservative_pass
            sums["expected_pass"] += float(outcome["passRate"])
            sums["cost"] += int(outcome["costRung"])
            prediction_histogram[selected] += 1
            cost_histogram[int(outcome["costRung"])] += 1
            predictions.append(
                {
                    "rowIndex": index,
                    "decisionId": row["meta"]["decisionId"],
                    "taskId": row["meta"]["taskId"],
                    "predicted": selected,
                    "passRate": outcome["passRate"],
                    "conservativePass": conservative_pass,
                    "costRung": outcome["costRung"],
                    "hard": hard,
                }
            )
    n = counts["n"]
    return {
        "rows": n,
        "conservativePassRate": counts["pass"] / n,
        "expectedPassRate": sums["expected_pass"] / n,
        "averageCost": sums["cost"] / n,
        "hard": {
            "rows": counts["hard_n"],
            "conservativePassRate": counts["hard_pass"] / counts["hard_n"] if counts["hard_n"] else None,
        },
        "predictionHistogram": dict(prediction_histogram),
        "costHistogram": {str(key): value for key, value in sorted(cost_histogram.items())},
    }, predictions


def write_json(path: str | Path, value: Any) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(value, indent=2) + "\n")


def write_jsonl(path: str | Path, rows: list[dict[str, Any]]) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("".join(json.dumps(row) + "\n" for row in rows))
