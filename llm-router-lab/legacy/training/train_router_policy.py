"""Train a full-trace router with offline counterfactual candidate rewards."""

from __future__ import annotations

import argparse
from contextlib import nullcontext
import json
import math
import os
import random
from pathlib import Path
from typing import Any

import torch
from transformers import get_cosine_schedule_with_warmup

from router_policy import (
    PolicyHead,
    action_space,
    audit_lengths,
    evaluate_rows,
    load_backbone,
    policy_logits,
    policy_loss,
    prompt_token_ids,
    read_jsonl,
    row_tensors,
    write_json,
    write_jsonl,
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--train", required=True)
    parser.add_argument("--val", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--model", default="Qwen/Qwen3.6-35B-A3B")
    parser.add_argument("--init-adapter", default=None, help="SFT adapter used to initialize the trainable LoRA")
    parser.add_argument("--resume-from-checkpoint", default=None, help="router-policy checkpoint to resume")
    parser.add_argument("--max-seq-length", type=int, default=32768)
    parser.add_argument("--max-overlength-fraction", type=float, default=0.05)
    parser.add_argument(
        "--activation-offload-min-tokens",
        type=int,
        default=None,
        help="offload saved autograd tensors to CPU for rows at or above this token count",
    )
    parser.add_argument("--epochs", type=int, default=1)
    parser.add_argument("--lr", type=float, default=5e-5)
    parser.add_argument("--head-lr", type=float, default=2e-4)
    parser.add_argument("--grad-accum", type=int, default=16)
    parser.add_argument("--max-grad-norm", type=float, default=1.0)
    parser.add_argument("--reference-coef", type=float, default=0.05)
    parser.add_argument("--entropy-coef", type=float, default=0.01)
    parser.add_argument("--lora-r", type=int, default=32)
    parser.add_argument("--lora-alpha", type=int, default=64)
    parser.add_argument("--save-steps", type=int, default=25)
    parser.add_argument("--eval-steps", type=int, default=25)
    parser.add_argument("--save-total-limit", type=int, default=4)
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--limit-train", type=int, default=None, help="smoke-test limit applied after length audit")
    parser.add_argument("--limit-val", type=int, default=None, help="smoke-test limit applied after length audit")
    parser.add_argument("--longest-first", action="store_true", help="smoke-test the longest accepted prompts first")
    return parser.parse_args()


def optimizer_for(model: Any, head: PolicyHead, lr: float, head_lr: float) -> torch.optim.Optimizer:
    groups = [
        {"params": [parameter for parameter in model.parameters() if parameter.requires_grad], "lr": lr},
        {"params": list(head.parameters()), "lr": head_lr},
    ]
    try:
        from bitsandbytes.optim import PagedAdamW8bit

        return PagedAdamW8bit(groups, betas=(0.9, 0.999), weight_decay=0.01)
    except ImportError:
        return torch.optim.AdamW(groups, betas=(0.9, 0.999), weight_decay=0.01)


def save_checkpoint(
    path: Path,
    model: Any,
    head: PolicyHead,
    optimizer: torch.optim.Optimizer,
    scheduler: Any,
    actions: list[str],
    state: dict[str, int],
    args: argparse.Namespace,
) -> None:
    path.mkdir(parents=True, exist_ok=True)
    model.save_pretrained(path)
    torch.save(head.state_dict(), path / "policy_head.pt")
    torch.save(
        {
            "optimizer": optimizer.state_dict(),
            "scheduler": scheduler.state_dict(),
            "state": state,
            "torch_rng": torch.get_rng_state(),
            "cuda_rng": torch.cuda.get_rng_state_all(),
        },
        path / "training_state.pt",
    )
    write_json(
        path / "policy_config.json",
        {
            "schemaVersion": 1,
            "actions": actions,
            "baseModel": args.model,
            "initialization": "resumed_checkpoint" if args.resume_from_checkpoint else (
                "adapter" if args.init_adapter else "base_model"
            ),
            "maxSeqLength": args.max_seq_length,
            "activationOffloadMinTokens": args.activation_offload_min_tokens,
            "objective": {
                "kind": "offline_full_information_expected_reward",
                "referenceCoef": args.reference_coef,
                "entropyCoef": args.entropy_coef,
            },
        },
    )


def prune_checkpoints(out: Path, keep: int) -> None:
    checkpoints = sorted(
        [path for path in out.glob("checkpoint-*") if path.is_dir()],
        key=lambda path: int(path.name.split("-")[-1]),
    )
    for path in checkpoints[:-keep]:
        import shutil

        shutil.rmtree(path)


def main() -> None:
    args = parse_args()
    if args.resume_from_checkpoint and args.init_adapter:
        raise SystemExit("use either --resume-from-checkpoint or --init-adapter, not both")
    if args.activation_offload_min_tokens is not None and args.activation_offload_min_tokens < 1:
        raise SystemExit("--activation-offload-min-tokens must be positive")
    if not torch.cuda.is_available():
        raise SystemExit("router policy training requires CUDA")
    os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
    random.seed(args.seed)
    torch.manual_seed(args.seed)
    torch.cuda.manual_seed_all(args.seed)
    torch.backends.cuda.matmul.allow_tf32 = True

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    train_rows = read_jsonl(args.train)
    val_rows = read_jsonl(args.val)
    if not train_rows or not val_rows:
        raise SystemExit("router policy training requires non-empty train and monitoring datasets")
    actions = action_space(train_rows + val_rows)
    adapter = args.resume_from_checkpoint or args.init_adapter
    tokenizer, model, backbone = load_backbone(
        args.model,
        adapter,
        trainable=True,
        lora_r=args.lora_r,
        lora_alpha=args.lora_alpha,
    )
    device = next(backbone.parameters()).device
    head = PolicyHead(model.config.hidden_size, len(actions)).to(device)
    if args.resume_from_checkpoint:
        head.load_state_dict(torch.load(Path(args.resume_from_checkpoint) / "policy_head.pt", map_location=device, weights_only=True))

    train_rows, train_lengths = audit_lengths(tokenizer, train_rows, args.max_seq_length, args.max_overlength_fraction)
    val_rows, val_lengths = audit_lengths(tokenizer, val_rows, args.max_seq_length, args.max_overlength_fraction)
    if args.longest_first:
        train_rows.sort(key=lambda row: len(prompt_token_ids(tokenizer, row)), reverse=True)
        val_rows.sort(key=lambda row: len(prompt_token_ids(tokenizer, row)), reverse=True)
    if args.limit_train is not None:
        train_rows = train_rows[: args.limit_train]
    if args.limit_val is not None:
        val_rows = val_rows[: args.limit_val]
    write_json(out / "length_report.json", {"train": train_lengths, "val": val_lengths})
    print(json.dumps({"trainLengths": train_lengths["tokenLengths"], "valLengths": val_lengths["tokenLengths"]}), flush=True)

    steps_per_epoch = math.ceil(len(train_rows) / args.grad_accum)
    total_steps = args.epochs * steps_per_epoch
    optimizer = optimizer_for(model, head, args.lr, args.head_lr)
    scheduler = get_cosine_schedule_with_warmup(optimizer, max(1, int(total_steps * 0.03)), total_steps)
    state = {"epoch": 0, "exampleOffset": 0, "globalStep": 0}
    if args.resume_from_checkpoint:
        saved = torch.load(Path(args.resume_from_checkpoint) / "training_state.pt", map_location="cpu", weights_only=False)
        optimizer.load_state_dict(saved["optimizer"])
        scheduler.load_state_dict(saved["scheduler"])
        state = saved["state"]
        torch.set_rng_state(saved["torch_rng"])
        torch.cuda.set_rng_state_all(saved["cuda_rng"])

    print(f"actions={actions}", flush=True)
    print(f"trainable parameters={sum(parameter.numel() for parameter in model.parameters() if parameter.requires_grad):,}", flush=True)
    optimizer.zero_grad(set_to_none=True)
    for epoch in range(state["epoch"], args.epochs):
        order = list(range(len(train_rows)))
        random.Random(args.seed + epoch).shuffle(order)
        start = state["exampleOffset"] if epoch == state["epoch"] else 0
        model.train()
        head.train()
        running = {"loss": 0.0, "reward": 0.0, "kl": 0.0, "entropy": 0.0, "n": 0}
        for offset in range(start, len(order)):
            row = train_rows[order[offset]]
            token_count = len(prompt_token_ids(tokenizer, row))
            use_activation_offload = (
                args.activation_offload_min_tokens is not None
                and token_count >= args.activation_offload_min_tokens
            )
            activation_context = (
                torch.autograd.graph.save_on_cpu(pin_memory=True)
                if use_activation_offload
                else nullcontext()
            )
            with activation_context:
                logits = policy_logits(tokenizer, backbone, head, row, device)
                offered, rewards, reference_index = row_tensors(row, actions, device)
                loss, components = policy_loss(
                    logits,
                    rewards,
                    offered,
                    reference_index,
                    args.reference_coef,
                    args.entropy_coef,
                )
                (loss / args.grad_accum).backward()
            running["loss"] += float(loss.detach())
            running["reward"] += float(components["expected_reward"])
            running["kl"] += float(components["reference_kl"])
            running["entropy"] += float(components["entropy"])
            running["n"] += 1
            boundary = (offset + 1) % args.grad_accum == 0 or offset + 1 == len(order)
            if not boundary:
                continue
            torch.nn.utils.clip_grad_norm_(
                [parameter for parameter in list(model.parameters()) + list(head.parameters()) if parameter.requires_grad],
                args.max_grad_norm,
            )
            optimizer.step()
            scheduler.step()
            optimizer.zero_grad(set_to_none=True)
            state = {"epoch": epoch, "exampleOffset": offset + 1, "globalStep": state["globalStep"] + 1}
            n = running["n"]
            print(
                f"step={state['globalStep']}/{total_steps} epoch={epoch + 1} examples={offset + 1}/{len(order)} "
                f"loss={running['loss'] / n:.4f} reward={running['reward'] / n:.4f} "
                f"ref_kl={running['kl'] / n:.4f} entropy={running['entropy'] / n:.4f} "
                f"tokens={token_count} offload={use_activation_offload} lr={scheduler.get_last_lr()[0]:.2e}",
                flush=True,
            )
            running = {"loss": 0.0, "reward": 0.0, "kl": 0.0, "entropy": 0.0, "n": 0}
            should_save = state["globalStep"] % args.save_steps == 0 or state["globalStep"] == total_steps
            if should_save:
                checkpoint = out / f"checkpoint-{state['globalStep']}"
                save_checkpoint(checkpoint, model, head, optimizer, scheduler, actions, state, args)
                prune_checkpoints(out, args.save_total_limit)
                print(f"saved {checkpoint}", flush=True)
            if state["globalStep"] % args.eval_steps == 0 or state["globalStep"] == total_steps:
                model.eval()
                metrics, predictions = evaluate_rows(tokenizer, backbone, head, val_rows, actions, device)
                write_json(out / f"eval-step-{state['globalStep']}.json", metrics)
                write_jsonl(out / f"predictions-step-{state['globalStep']}.jsonl", predictions)
                print(f"eval step={state['globalStep']} {json.dumps(metrics)}", flush=True)
                model.train()
                head.train()
        state = {"epoch": epoch + 1, "exampleOffset": 0, "globalStep": state["globalStep"]}

    save_checkpoint(out, model, head, optimizer, scheduler, actions, state, args)
    print(f"final policy saved to {out}", flush=True)


if __name__ == "__main__":
    main()
