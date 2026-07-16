"""Audit full router-policy prompts with the actual training tokenizer."""

from __future__ import annotations

import argparse
import json

from transformers import AutoTokenizer

from router_policy import audit_lengths, read_jsonl, write_json


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--train", required=True)
    parser.add_argument("--val", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--model", default="Qwen/Qwen3.6-35B-A3B")
    parser.add_argument("--max-seq-length", type=int, default=32768)
    parser.add_argument("--max-overlength-fraction", type=float, default=0.05)
    args = parser.parse_args()
    tokenizer = AutoTokenizer.from_pretrained(args.model)
    _, train = audit_lengths(
        tokenizer,
        read_jsonl(args.train),
        args.max_seq_length,
        args.max_overlength_fraction,
    )
    _, val = audit_lengths(
        tokenizer,
        read_jsonl(args.val),
        args.max_seq_length,
        args.max_overlength_fraction,
    )
    report = {"train": train, "val": val}
    write_json(args.out, report)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
