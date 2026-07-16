"""Train a decision-balanced DPO action head over frozen full-trace SFT features."""

from __future__ import annotations

import argparse
import json
import math
import random
from pathlib import Path
from typing import Any

import torch

from router_dpo import (
    PolicyHead,
    action_space,
    audit_lengths,
    dpo_row_loss,
    evaluate_features,
    load_frozen_policy,
    load_or_encode_features,
    read_jsonl,
    write_json,
    write_jsonl,
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--train", required=True)
    parser.add_argument("--eval", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--model", default="Qwen/Qwen3.6-35B-A3B")
    parser.add_argument("--init-adapter", required=True)
    parser.add_argument("--max-seq-length", type=int, default=32768)
    parser.add_argument("--epochs", type=int, default=4)
    parser.add_argument("--batch-size", type=int, default=8)
    parser.add_argument("--lr", type=float, default=2e-4)
    parser.add_argument("--beta", type=float, default=0.1)
    parser.add_argument("--eval-steps", type=int, default=10)
    parser.add_argument("--save-steps", type=int, default=10)
    parser.add_argument("--seed", type=int, default=7)
    return parser.parse_args()


def save_checkpoint(
    path: Path,
    head: PolicyHead,
    optimizer: torch.optim.Optimizer,
    actions: list[str],
    step: int,
    args: argparse.Namespace,
) -> None:
    path.mkdir(parents=True, exist_ok=True)
    torch.save(head.state_dict(), path / "policy_head.pt")
    torch.save({"optimizer": optimizer.state_dict(), "step": step}, path / "training_state.pt")
    write_json(
        path / "policy_config.json",
        {
            "schemaVersion": 1,
            "kind": "router_dpo_action_head",
            "actions": actions,
            "baseModel": args.model,
            "initAdapter": args.init_adapter,
            "maxSeqLength": args.max_seq_length,
            "objective": {
                "kind": "decision_balanced_action_dpo",
                "beta": args.beta,
                "reference": "frozen initial action logits over frozen run4 SFT features",
            },
        },
    )


def write_evaluations(
    out: Path,
    step: int,
    train_rows: list[dict[str, Any]],
    eval_rows: list[dict[str, Any]],
    train_features: torch.Tensor,
    eval_features: torch.Tensor,
    head: PolicyHead,
    actions: list[str],
    device: torch.device,
) -> None:
    train_metrics, train_predictions = evaluate_features(train_rows, train_features, head, actions, device)
    eval_metrics, eval_predictions = evaluate_features(eval_rows, eval_features, head, actions, device)
    write_json(out / f"train-fit-step-{step}.json", train_metrics)
    write_jsonl(out / f"train-fit-predictions-step-{step}.jsonl", train_predictions)
    write_json(out / f"task-disjoint-eval-step-{step}.json", eval_metrics)
    write_jsonl(out / f"task-disjoint-predictions-step-{step}.jsonl", eval_predictions)
    print(
        f"eval step={step} train_fit={json.dumps(train_metrics)} "
        f"task_disjoint={json.dumps(eval_metrics)}",
        flush=True,
    )


def main() -> None:
    args = parse_args()
    if not torch.cuda.is_available():
        raise SystemExit("router DPO feature encoding requires CUDA")
    random.seed(args.seed)
    torch.manual_seed(args.seed)
    torch.cuda.manual_seed_all(args.seed)
    torch.backends.cuda.matmul.allow_tf32 = True

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    train_rows = read_jsonl(args.train)
    eval_rows = read_jsonl(args.eval)
    if not train_rows or not eval_rows:
        raise SystemExit("router DPO requires non-empty train and eval datasets")
    actions = action_space(train_rows + eval_rows)
    tokenizer, model = load_frozen_policy(args.model, args.init_adapter)
    device = next(model.parameters()).device
    length_report = {
        "train": audit_lengths(tokenizer, train_rows, args.max_seq_length),
        "eval": audit_lengths(tokenizer, eval_rows, args.max_seq_length),
    }
    write_json(out / "length_report.json", length_report)
    print(json.dumps(length_report), flush=True)

    train_features = load_or_encode_features(
        out / "train_features.pt", tokenizer, model, train_rows, device
    )
    eval_features = load_or_encode_features(out / "eval_features.pt", tokenizer, model, eval_rows, device)
    del model
    torch.cuda.empty_cache()

    head = PolicyHead(train_features.shape[1], len(actions)).to(device)
    with torch.no_grad():
        reference_logits = head(train_features.to(device)).detach()
    torch.save(reference_logits.cpu(), out / "reference_logits.pt")
    optimizer = torch.optim.AdamW(head.parameters(), lr=args.lr, weight_decay=0.01)
    batches_per_epoch = math.ceil(len(train_rows) / args.batch_size)
    total_steps = args.epochs * batches_per_epoch
    write_evaluations(
        out,
        0,
        train_rows,
        eval_rows,
        train_features,
        eval_features,
        head,
        actions,
        device,
    )

    step = 0
    for epoch in range(args.epochs):
        order = list(range(len(train_rows)))
        random.Random(args.seed + epoch).shuffle(order)
        for start in range(0, len(order), args.batch_size):
            batch = order[start : start + args.batch_size]
            optimizer.zero_grad(set_to_none=True)
            losses: list[torch.Tensor] = []
            accuracies: list[float] = []
            margins: list[float] = []
            for index in batch:
                logits = head(train_features[index].to(device))
                loss, metrics = dpo_row_loss(
                    logits,
                    reference_logits[index],
                    train_rows[index]["preferences"],
                    actions,
                    [outcome["modelId"] for outcome in train_rows[index]["outcomes"]],
                    args.beta,
                )
                losses.append(loss)
                accuracies.append(metrics["accuracy"])
                margins.append(metrics["margin"])
            batch_loss = torch.stack(losses).mean()
            batch_loss.backward()
            torch.nn.utils.clip_grad_norm_(head.parameters(), 1.0)
            optimizer.step()
            step += 1
            print(
                f"step={step}/{total_steps} epoch={epoch + 1} loss={float(batch_loss.detach()):.4f} "
                f"preference_accuracy={sum(accuracies) / len(accuracies):.3f} "
                f"margin={sum(margins) / len(margins):.3f}",
                flush=True,
            )
            if step % args.save_steps == 0 or step == total_steps:
                save_checkpoint(out / f"checkpoint-{step}", head, optimizer, actions, step, args)
            if step % args.eval_steps == 0 or step == total_steps:
                write_evaluations(
                    out,
                    step,
                    train_rows,
                    eval_rows,
                    train_features,
                    eval_features,
                    head,
                    actions,
                    device,
                )

    save_checkpoint(out, head, optimizer, actions, step, args)
    print(f"final DPO action head saved to {out}", flush=True)


if __name__ == "__main__":
    main()
