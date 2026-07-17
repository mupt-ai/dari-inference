"""Evaluate a trained full-trace router policy head on stored outcomes."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import torch

from router_policy import PolicyHead, audit_lengths, evaluate_rows, load_backbone, read_jsonl, write_json, write_jsonl


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", required=True)
    parser.add_argument("--adapter", required=True)
    parser.add_argument("--out-json", required=True)
    parser.add_argument("--out-rows", required=True)
    parser.add_argument("--model", default=None)
    parser.add_argument("--max-seq-length", type=int, default=None, help="eval-only override; defaults to the checkpoint training window")
    parser.add_argument("--max-overlength-fraction", type=float, default=0.05)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    adapter = Path(args.adapter)
    config = json.loads((adapter / "policy_config.json").read_text())
    model_name = args.model or config["baseModel"]
    actions = config["actions"]
    tokenizer, model, backbone = load_backbone(model_name, str(adapter), trainable=False)
    device = next(backbone.parameters()).device
    head = PolicyHead(model.config.hidden_size, len(actions)).to(device)
    head.load_state_dict(torch.load(adapter / "policy_head.pt", map_location=device, weights_only=True))
    rows, lengths = audit_lengths(
        tokenizer,
        read_jsonl(args.data),
        args.max_seq_length if args.max_seq_length is not None else int(config["maxSeqLength"]),
        args.max_overlength_fraction,
    )
    model.eval()
    metrics, predictions = evaluate_rows(tokenizer, backbone, head, rows, actions, device)
    metrics["lengthAudit"] = lengths
    write_json(args.out_json, metrics)
    write_jsonl(args.out_rows, predictions)
    print(json.dumps(metrics, indent=2))


if __name__ == "__main__":
    main()
