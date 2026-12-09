"""Train a Qwen4 draft model on the target's own text.

    python -m training.qwen4_dflash.train DRAFT TARGET FEATURES OUT
        [--held FEATURES] [--steps N] [--rate R] [--mix agent=4,code=2,...]

DRAFT is the draft model to start from (`RadixArk/Qwen4-35B-A3B-Dflash2`,
Apache-2.0), TARGET the bf16 target checkpoint, whose embedding and
vocabulary head the draft shares, FEATURES what `capture.py` wrote.

A step draws windows of sequences and, in each, anchors where the target
was writing. A block at an anchor sees the features before it and predicts
the seven tokens after it. The loss is SpecForge's DFlash 2 objective: cross
entropy of each row's token, later rows weighing exp(-(k - 1) / gamma), plus
the selector's cross entropy over each row's top candidates where the token
is among them, given the true token before.

`--held` features are never trained on: every `--every` steps the tokens a
round would yield on them are printed for each kind of text (greedy, the
selector's path, all seven drafts verified), and the best checkpoint by
their mean is kept in OUT.
"""

import argparse
import json
import math
import random
import time
from pathlib import Path

import numpy as np
import torch
import torch.nn.functional as F
from safetensors import safe_open

from .drafter import Drafter

parser = argparse.ArgumentParser()
parser.add_argument("draft", type=Path)
parser.add_argument("target", type=Path)
parser.add_argument("features", type=Path)
parser.add_argument("out", type=Path)
parser.add_argument("--held", type=Path)
parser.add_argument("--steps", type=int, default=6000)
parser.add_argument("--rate", type=float, default=1e-4)
parser.add_argument("--warm", type=int, default=200)
parser.add_argument("--windows", type=int, default=8, help="windows a step")
parser.add_argument("--anchors", type=int, default=256, help="blocks a window")
parser.add_argument(
    "--span", type=int, default=4096, help="positions a window holds at most"
)
parser.add_argument("--gamma", type=float, default=7.0)
parser.add_argument("--mix", default="agent=4,calls=1,code=2,edit=1.5,chat=1.5")
parser.add_argument("--every", type=int, default=500)
parser.add_argument("--seed", type=int, default=0)
args = parser.parse_args()
torch.manual_seed(args.seed)
rng = random.Random(args.seed)
torch.backends.cuda.matmul.allow_tf32 = True


def tensor(snapshot, name):
    """One tensor of a sharded checkpoint."""
    index = json.loads((snapshot / "model.safetensors.index.json").read_text())[
        "weight_map"
    ]
    with safe_open(str(snapshot / index[name]), "pt") as shard:
        return shard.get_tensor(name)


embed = tensor(args.target, "model.language_model.embed_tokens.weight").cuda()
head = tensor(args.target, "lm_head.weight").cuda()
model = Drafter(args.draft, embed, head).cuda()
B = model.block
weights = torch.exp(
    -torch.arange(B - 1, device="cuda") / args.gamma
)  # By row after the anchor.


def load(directory):
    rows = [json.loads(line) for line in open(directory / "index.jsonl")]
    for row in rows:
        row["path"] = directory / row["file"]
        # Anchors: a block's pending token and the token after it are the target's.
        row["anchors"] = np.concatenate(
            [
                np.arange(start, end - 1)
                for start, end in row["spans"]
                if end - start >= 2
            ]
            or [np.zeros(0, int)]
        )
        row["ends"] = np.concatenate(
            [
                np.full(max(end - 1 - start, 0), end)
                for start, end in row["spans"]
                if end - start >= 2
            ]
            or [np.zeros(0, int)]
        )
    return [row for row in rows if len(row["anchors"])]


def blocks(row, count, pick):
    """A window of a sequence and up to `count` anchors in it: (features,
    the window's first position, anchors, their tokens, the seven tokens
    after each, which of those the target wrote)."""
    ids, anchors, ends = row["ids"], row["anchors"], row["ends"]
    first = 0
    if len(ids) > args.span:
        # A window that ends somewhere the target was writing.
        last = int(anchors[pick.randrange(len(anchors))]) + B
        first = max(min(last, len(ids)) - args.span, 0)
    stop = first + args.span
    # An anchor has the window's history behind it, or the sequence's start.
    usable = (
        (anchors + B <= stop)
        & ((anchors >= first + model.window // 2) | (first == 0))
        & (anchors >= 1)
    )
    anchors, ends = anchors[usable], ends[usable]
    if not len(anchors):
        return None
    if len(anchors) > count:
        chosen = np.sort(np.array(pick.sample(range(len(anchors)), count)))
        anchors, ends = anchors[chosen], ends[chosen]
    context = torch.from_numpy(
        np.load(row["path"], mmap_mode="r")[first:stop].astype(np.float32)
    )
    tokens = np.array(ids + [0] * B)
    after = anchors[:, None] + np.arange(1, B)
    return (
        context.cuda(),
        first,
        torch.from_numpy(anchors).cuda(),
        torch.from_numpy(tokens[anchors]).cuda(),
        torch.from_numpy(tokens[after]).cuda(),
        torch.from_numpy(after < ends[:, None]).cuda(),
    )


def forward(batch):
    """(loss, drafts kept per block when all seven are verified)."""
    context, first, anchors, tokens, labels, real = batch
    rows = model(context, first, tokens, anchors)[:, 1:]  # [A, 7, hidden]
    with torch.autocast("cuda", dtype=torch.bfloat16):
        unary = model.logits(rows)
    weight = weights * real
    token = F.cross_entropy(
        unary.flatten(0, 1), labels.flatten(), reduction="none"
    ).view_as(labels)
    values, ids = unary.topk(model.candidates, dim=-1)
    before = torch.cat([tokens[:, None], labels[:, :-1]], dim=1)
    scores = model.select(rows, values, ids, before)
    covered = ids == labels[..., None]
    chosen = F.cross_entropy(
        scores.flatten(0, 1), covered.long().argmax(-1).flatten(), reduction="none"
    ).view_as(labels) * covered.any(-1)
    loss = ((token + chosen) * weight).sum() / weight.sum()
    with torch.no_grad():
        right = (
            ids.gather(-1, scores.argmax(-1, keepdim=True)).squeeze(-1) == labels
        ) & real
        kept = right.long().cumprod(dim=1).sum(dim=1).float()
    return loss, kept


@torch.no_grad()
def measure(rows, most=4000):
    """Tokens a round yields on held text, by kind: one plus the drafts kept."""
    model.eval()
    pick = random.Random(1)
    kept = {}
    for row in rows:
        seen = kept.setdefault(row["kind"], [])
        if sum(len(k) for k in seen) < most and (batch := blocks(row, 128, pick)):
            seen.append(forward(batch)[1].cpu())
    model.train()
    return {
        kind: round(1 + float(torch.cat(values).mean()), 3)
        for kind, values in sorted(kept.items())
    }


train = load(args.features)
held = load(args.held) if args.held else []
mix = {
    kind: float(share)
    for kind, share in (part.split("=") for part in args.mix.split(","))
}
kinds = {kind: [row for row in train if row["kind"] == kind] for kind in mix}
kinds = {kind: rows for kind, rows in kinds.items() if rows}
print({kind: len(rows) for kind, rows in kinds.items()}, "held", len(held), flush=True)
trained = [p for p in model.parameters() if p.requires_grad]
optimizer = torch.optim.AdamW(
    trained, lr=args.rate, betas=(0.9, 0.95), weight_decay=0.0
)
args.out.mkdir(parents=True, exist_ok=True)
log = open(args.out / "log.jsonl", "a")
best = 0.0
if held:
    start = measure(held)
    best = sum(start.values()) / len(start)
    print("step 0 held", start, flush=True)
    log.write(json.dumps({"step": 0, "held": start}) + "\n")
began, lost, kept = time.time(), 0.0, []
for step in range(1, args.steps + 1):
    rate = (
        args.rate
        * min(step / args.warm, 1.0)
        * (0.5 + 0.5 * math.cos(math.pi * step / args.steps))
    )
    for group in optimizer.param_groups:
        group["lr"] = rate
    optimizer.zero_grad(set_to_none=True)
    done = 0
    while done < args.windows:
        kind = rng.choices(list(kinds), [mix[k] for k in kinds])[0]
        batch = blocks(rng.choice(kinds[kind]), args.anchors, rng)
        if batch is None:
            continue
        loss, yielded = forward(batch)
        (loss / args.windows).backward()
        lost += float(loss) / args.windows
        kept.append(yielded.mean().item())
        done += 1
    torch.nn.utils.clip_grad_norm_(trained, 1.0)
    optimizer.step()
    if step % 20 == 0:
        row = {
            "step": step,
            "loss": round(lost / 20, 4),
            "tokens": round(1 + sum(kept) / len(kept), 3),
            "rate": rate,
            "s": round(time.time() - began),
        }
        print(row, flush=True)
        log.write(json.dumps(row) + "\n")
        log.flush()
        lost, kept = 0.0, []
    if step % args.every == 0 or step == args.steps:
        model.save(args.out / "last")
        if held:
            now = measure(held)
            mean = sum(now.values()) / len(now)
            print(f"step {step} held", now, flush=True)
            log.write(json.dumps({"step": step, "held": now}) + "\n")
            log.flush()
            if mean > best:
                best = mean
                model.save(args.out / "best")
