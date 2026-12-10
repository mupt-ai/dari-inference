"""What a draft model reads of the target, for every position of the training
sequences: the target run over each sequence once, its features kept.

    python -m training.qwen4_dflash.capture TARGET DRAFT DATA OUT [--tokens N]
        [--raw] [--raw-fp8] [--topk K]

TARGET is the publisher's bf16 checkpoint (`Qwen/Qwen4-35B-A3B`), run with
transformers; DATA the directory of `generate.py`'s JSONL files; OUT gets one
float16 array [tokens, hidden] a sequence and an `index.jsonl`.

A position's feature under a tapped layer L is what layer L + 1 reads from
the four residual streams L left (its hyper-connection read, 2,048 wide):
the reading under which the published draft model drafts what it was trained
to (`experiments/qwen4_dflash_accept.py`), and the one
`engines/qwen4/dflash.py` computes on a Mac. The draft's first step, a
projection of the five taps and a norm, is stored as float16; with `--raw`
or `--raw-fp8` the five taps themselves are also kept so `fc` and
`hidden_norm` can be trained. With `--topk K`, the target's top-K next-token
ids and logits at every generated position are also saved for KL distillation.

When `--topk` is 0, the target stops after the last tapped layer's read (62 GB
in bf16); with `--topk > 0`, all 40 layers and `lm_head` stay on the GPU
(~70 GB). The n-gram table (40 GB) always stays in host memory.
"""

import argparse
import hashlib
import json
import time
from pathlib import Path

import numpy as np
import torch
from safetensors.torch import load_file
from transformers import AutoModelForImageTextToText, DynamicCache

from .drafter import rms

parser = argparse.ArgumentParser()
parser.add_argument("target")
parser.add_argument("draft", type=Path)
parser.add_argument("data", type=Path)
parser.add_argument("out", type=Path)
parser.add_argument(
    "--tokens", type=int, default=8192, help="tokens a forward, padding included"
)
parser.add_argument(
    "--chunk", type=int, default=4096, help="tokens a forward of a long sequence"
)
parser.add_argument("--limit", type=int, help="sequences of each kind at most")
parser.add_argument(
    "--kinds", help="comma-separated subset of kinds to capture (default all)"
)
parser.add_argument(
    "--feat-fp8",
    action="store_true",
    help="store projected features in float8_e4m3fn (uint8 view, half disk)",
)
parser.add_argument(
    "--raw", action="store_true", help="also keep the five taps in float16"
)
parser.add_argument(
    "--raw-fp8",
    action="store_true",
    help="also keep the five taps in float8_e4m3fn (uint8 view)",
)
parser.add_argument(
    "--topk",
    type=int,
    default=0,
    help="also keep target top-K next-token ids and logits at generated positions",
)
parser.add_argument(
    "--topk-only",
    action="store_true",
    help="backfill missing topk-*.npz files for sequences already in OUT/index.jsonl",
)
args = parser.parse_args()

config = json.loads((args.draft / "config.json").read_text())
taps = config["dflash_config"]["target_layer_ids"]
weights = load_file(str(args.draft / "model.safetensors"))
fc = weights["fc.weight"].float().cuda()
norm = weights["hidden_norm.weight"].float().cuda()

model = AutoModelForImageTextToText.from_pretrained(args.target, dtype=torch.bfloat16)
text = model.model.language_model
last = max(taps) + 1  # The layer whose read is the last tap.
model.model.visual = None
if args.topk:
    lm_head = model.lm_head.cuda().eval()
else:
    del text.layers[last + 1 :]
    model.lm_head = None
    lm_head = None


# The n-gram table (20B values) stays in host memory: the model looks it up
# where it lies. Everything else of the kept layers goes to the GPU.
large = [
    (module, child, part)
    for module in text.modules()
    for child, part in module.named_children()
    if isinstance(part, torch.nn.Embedding) and part.weight.numel() > 1 << 30
]
for module, child, _ in large:
    setattr(module, child, torch.nn.Identity())
text.cuda().eval()
for module, child, part in large:
    setattr(module, child, part)


class Done(Exception):
    pass


kept = {}


def keep(layer):
    def hook(module, inputs, output):
        kept[layer] = output[0]
        if not args.topk and layer == max(taps):
            raise Done

    return hook


for layer in taps:
    text.layers[layer + 1].attn_hyper_connection.register_forward_hook(keep(layer))


@torch.inference_mode()
def read(ids, **inputs):
    """The taps [rows, tokens, taps * hidden] (and final hidden states when
    `args.topk > 0`) of one forward."""
    out = None
    try:
        out = text(input_ids=ids.cuda(), **inputs)
    except Done:
        pass
    taps_cat = torch.cat([kept[layer] for layer in taps], dim=-1)
    hidden = out.last_hidden_state if args.topk else None
    return taps_cat, hidden


def features(batch, chunk):
    """The taps (and optional final hidden states) of right-padded sequences,
    or of one sequence longer than `chunk` read that many tokens at a time."""
    width = max(len(ids) for ids in batch)
    if width > chunk:
        (sequence,) = batch
        cache, out_taps, out_h = DynamicCache(config=text.config), [], []
        for at in range(0, width, chunk):
            ids = torch.tensor([sequence[at : at + chunk]])
            places = torch.arange(at, at + ids.shape[1])[None].cuda()
            t, h = read(ids, position_ids=places, cache=cache, use_cache=True)
            out_taps.append(t)
            if h is not None:
                out_h.append(h)
        return torch.cat(out_taps, dim=1), (torch.cat(out_h, dim=1) if out_h else None)
    ids = torch.zeros((len(batch), width), dtype=torch.long)
    mask = torch.zeros((len(batch), width), dtype=torch.long)
    for row, sequence in enumerate(batch):
        ids[row, : len(sequence)] = torch.tensor(sequence)
        mask[row, : len(sequence)] = 1
    return read(ids, attention_mask=mask.cuda(), use_cache=False)


@torch.inference_mode()
def save_topk(path, hidden, spans, k):
    """Top-k target next-token ids and logits for every position `p` where
    `p + 1` is inside a generated span (hidden[p] predicts ids[p + 1])."""
    parts = [np.arange(s, e - 1, dtype=np.int32) for s, e in spans if e - s >= 2]
    if not parts:
        np.savez(
            path,
            pos=np.zeros(0, np.int32),
            ids=np.zeros((0, k), np.int32),
            logits=np.zeros((0, k), np.float16),
        )
        return
    pos = np.unique(np.concatenate(parts))
    sel = hidden[torch.from_numpy(pos).long().cuda()]
    ids_out, logits_out = [], []
    for at in range(0, sel.shape[0], 512):
        logits = lm_head(sel[at : at + 512]).float()
        vals, idx = logits.topk(k, dim=-1)
        ids_out.append(idx.to(torch.int32).cpu().numpy())
        logits_out.append(vals.to(torch.float16).cpu().numpy())
    np.savez(
        path,
        pos=pos,
        ids=np.concatenate(ids_out, axis=0),
        logits=np.concatenate(logits_out, axis=0),
    )


wanted_kinds = (
    {k.strip() for k in args.kinds.split(",") if k.strip()} if args.kinds else None
)
rows = []
for path in sorted(args.data.glob("*.jsonl")):
    if wanted_kinds and path.stem not in wanted_kinds:
        continue
    some = [json.loads(line) for line in open(path)]
    rows += some[: args.limit]
args.out.mkdir(parents=True, exist_ok=True)
done = (
    {json.loads(line)["file"] for line in open(args.out / "index.jsonl")}
    if (args.out / "index.jsonl").exists()
    else set()
)


def name(row):
    """A sequence's file, by what it holds: the same across runs."""
    digest = hashlib.sha1(np.array(row["ids"], np.int64).tobytes()).hexdigest()
    return f"{row['kind']}-{digest[:16]}.npy"


# A run picks up where the last stopped: only sequences not in its index
# (or, with --topk-only, sequences in the index missing their topk-*.npz).
if args.topk_only:
    if not args.topk:
        raise SystemExit("--topk-only requires --topk K")
    existing = [json.loads(line) for line in open(args.out / "index.jsonl")]
    rows = sorted(
        (
            row
            for row in existing
            if not (args.out / ("topk-" + Path(row["file"]).stem + ".npz")).exists()
        ),
        key=lambda row: len(row["ids"]),
    )
    index = None
else:
    rows = sorted(
        (row for row in rows if name(row) not in done), key=lambda row: len(row["ids"])
    )
    index = open(args.out / "index.jsonl", "a")
began, count = time.time(), 0
at = 0
while at < len(rows):
    width = len(rows[at]["ids"])
    end = at + 1
    # Sorted by length: a batch is as many sequences as fit its padded size,
    # and a sequence read in chunks is a batch of its own.
    while (
        end < len(rows)
        and len(rows[end]["ids"]) <= args.chunk
        and (end - at + 1) * len(rows[end]["ids"]) <= args.tokens
    ):
        end += 1
    batch = rows[at:end]
    out_taps, out_h = features([row["ids"] for row in batch], args.chunk)
    for bi, (row, each) in enumerate(zip(batch, out_taps)):
        L = len(row["ids"])
        file = row["file"] if args.topk_only else name(row)
        if not args.topk_only:
            each = each[:L]
            proj = rms(each.float() @ fc.T, norm)
            if args.feat_fp8:
                fp8_p = proj.clamp(-448.0, 448.0).to(torch.float8_e4m3fn)
                np.save(args.out / file, fp8_p.view(torch.uint8).cpu().numpy())
            else:
                np.save(args.out / file, proj.half().cpu().numpy())
            if args.raw:
                np.save(args.out / ("raw-" + file), each.half().cpu().numpy())
            if args.raw_fp8:
                fp8 = each.float().clamp(-448.0, 448.0).to(torch.float8_e4m3fn)
                np.save(args.out / ("fp8-" + file), fp8.view(torch.uint8).cpu().numpy())
        if args.topk:
            save_topk(
                args.out / ("topk-" + Path(file).stem + ".npz"),
                out_h[bi, :L],
                row["spans"],
                args.topk,
            )
        if index is not None:
            # Written last: a sequence in the index has its features on disk.
            index.write(json.dumps({"file": file, **row}) + "\n")
    if index is not None:
        index.flush()
    count += sum(len(row["ids"]) for row in batch)
    at = end
    if count and at % 50 < len(batch):
        rate = count / (time.time() - began)
        print(f"{at}/{len(rows)} sequences, {rate:.0f} tokens a second", flush=True)
print("done", flush=True)
