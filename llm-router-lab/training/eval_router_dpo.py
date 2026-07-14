"""Evaluate a saved router DPO action head on stored official candidate outcomes."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import torch

from router_dpo import (
    PolicyHead,
    action_space,
    audit_lengths,
    evaluate_features,
    load_frozen_policy,
    load_or_encode_features,
    read_jsonl,
    write_json,
    write_jsonl,
)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", required=True)
    parser.add_argument("--checkpoint", required=True)
    parser.add_argument("--out-json", required=True)
    parser.add_argument("--out-rows", required=True)
    parser.add_argument("--feature-cache", required=True)
    args = parser.parse_args()

    checkpoint = Path(args.checkpoint)
    config = json.loads((checkpoint / "policy_config.json").read_text())
    rows = read_jsonl(args.data)
    actions = action_space(rows)
    if actions != config["actions"]:
        raise SystemExit("checkpoint and dataset action spaces differ")
    tokenizer, model = load_frozen_policy(config["baseModel"], config["initAdapter"])
    device = next(model.parameters()).device
    audit = audit_lengths(tokenizer, rows, int(config["maxSeqLength"]))
    features = load_or_encode_features(Path(args.feature_cache), tokenizer, model, rows, device)
    head = PolicyHead(features.shape[1], len(actions)).to(device)
    head.load_state_dict(
        torch.load(checkpoint / "policy_head.pt", map_location=device, weights_only=True)
    )
    metrics, predictions = evaluate_features(rows, features, head, actions, device)
    metrics["lengthAudit"] = audit
    write_json(args.out_json, metrics)
    write_jsonl(args.out_rows, predictions)
    print(json.dumps(metrics, indent=2))


if __name__ == "__main__":
    main()
