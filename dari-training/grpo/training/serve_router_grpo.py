"""Serve the trainable router policy over the GRPO HTTP protocol."""

from __future__ import annotations

import argparse
from pathlib import Path

import torch

from policy_http import serve
from policy_runtime import GrpoPolicyConfig, GrpoPolicyRuntime


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True)
    parser.add_argument("--model", default="Qwen/Qwen3.6-35B-A3B")
    parser.add_argument(
        "--reasoning-strength",
        default=None,
        choices=("low", "medium", "high", "xhigh"),
        help="Muse chat-template reasoning level; required for Muse models",
    )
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
    parser.add_argument("--max-thinking-tokens", type=int, default=256)
    parser.add_argument("--max-sample-batch-size", type=int, default=8)
    parser.add_argument("--sample-batch-wait-ms", type=float, default=50.0)
    parser.add_argument("--max-grad-norm", type=float, default=1.0)
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--update-batch-size", type=int, default=1)
    parser.add_argument("--update-batch-token-budget", type=int, default=0)
    return parser.parse_args()


def policy_config(args: argparse.Namespace) -> GrpoPolicyConfig:
    return GrpoPolicyConfig(
        output_dir=Path(args.out),
        model_name=args.model,
        reasoning_strength=args.reasoning_strength,
        resume_checkpoint=(
            Path(args.resume_from_checkpoint)
            if args.resume_from_checkpoint is not None
            else None
        ),
        learning_rate=args.lr,
        lora_r=args.lora_r,
        lora_alpha=args.lora_alpha,
        clip_epsilon=args.clip_epsilon,
        temperature=args.temperature,
        max_prompt_tokens=args.max_prompt_tokens,
        max_update_prompt_tokens=args.max_update_prompt_tokens,
        max_thinking_tokens=args.max_thinking_tokens,
        max_sample_batch_size=args.max_sample_batch_size,
        sample_batch_wait_seconds=args.sample_batch_wait_ms / 1000.0,
        max_grad_norm=args.max_grad_norm,
        seed=args.seed,
        update_batch_size=args.update_batch_size,
        update_batch_token_budget=args.update_batch_token_budget,
    )


def main() -> None:
    args = parse_args()
    if not torch.cuda.is_available():
        raise SystemExit("GRPO policy serving requires CUDA")
    # The runtime coalesces overlapping `/sample` calls into one decode.
    serve(GrpoPolicyRuntime(policy_config(args)), args.host, args.port)


if __name__ == "__main__":
    main()
