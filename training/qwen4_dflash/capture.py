"""What a draft model reads of the target, for every position of the training
sequences: the target run over each sequence once, its features kept.

    python -m training.qwen4_dflash.capture TARGET DRAFT DATA OUT [--tokens N]

TARGET is the publisher's bf16 checkpoint (`Qwen/Qwen4-35B-A3B`), run with
transformers; DATA the directory of `generate.py`'s JSONL files; OUT gets one
float16 array [tokens, hidden] a sequence and an `index.jsonl`.

A position's feature under a tapped layer L is what layer L + 1 reads from
the four residual streams L left (its hyper-connection read, 2,048 wide):
the reading under which the published draft model drafts what it was trained
to (`experiments/qwen4_dflash_accept.py`), and the one
`engines/qwen4/dflash.py` computes on a Mac. The draft's first step, a
projection of the five taps and a norm, is not trained here, so its output
is what is stored: a fifth of the taps' size.

The target stops after the last tapped layer's read, and only its layers up
to there are on the GPU (62 GB in bf16); the n-gram table (40 GB) stays in
host memory.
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
    "--raw", action="store_true", help="also keep the five taps of each sequence"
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
del text.layers[last + 1 :]
model.lm_head = model.model.visual = None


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
        if layer == max(taps):
            raise Done

    return hook


for layer in taps:
    text.layers[layer + 1].attn_hyper_connection.register_forward_hook(keep(layer))


@torch.inference_mode()
def read(ids, **inputs):
    """The taps [rows, tokens, taps * hidden] of one forward."""
    try:
        text(input_ids=ids.cuda(), **inputs)
    except Done:
        pass
    return torch.cat([kept[layer] for layer in taps], dim=-1)


def features(batch, chunk):
    """The taps of right-padded sequences, or of one sequence longer than
    `chunk` read that many tokens at a time (the reference attention scores
    every token against every block before it at once, 14 GB for 5,000
    tokens: a chunk's rows against the cache stay small).

    The two readings of a sequence differ by a third in RMS, as do a
    sequence's first rows read with and without the rest of it: in bf16 the
    order of a product's sums depends on its shape, and the routing of 36
    layers of experts magnifies what that moves. The draft does not care:
    the published one yields the same tokens a round on either (4.35 and
    4.38 on held code, 5.73 and 5.80 on edits)."""
    width = max(len(ids) for ids in batch)
    if width > chunk:
        (sequence,) = batch
        cache, out = DynamicCache(config=text.config), []
        for at in range(0, width, chunk):
            ids = torch.tensor([sequence[at : at + chunk]])
            places = torch.arange(at, at + ids.shape[1])[None].cuda()
            out.append(read(ids, position_ids=places, cache=cache, use_cache=True))
        return torch.cat(out, dim=1)
    ids = torch.zeros((len(batch), width), dtype=torch.long)
    mask = torch.zeros((len(batch), width), dtype=torch.long)
    for row, sequence in enumerate(batch):
        ids[row, : len(sequence)] = torch.tensor(sequence)
        mask[row, : len(sequence)] = 1
    return read(ids, attention_mask=mask.cuda(), use_cache=False)


rows = []
for path in sorted(args.data.glob("*.jsonl")):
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


# A run picks up where the last stopped: only sequences not in its index.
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
    out = features([row["ids"] for row in batch], args.chunk)
    for row, each in zip(batch, out):
        each = each[: len(row["ids"])]
        file = name(row)
        np.save(args.out / file, rms(each.float() @ fc.T, norm).half().cpu().numpy())
        if args.raw:
            np.save(args.out / ("raw-" + file), each.half().cpu().numpy())
        # Written last: a sequence in the index has its features on disk.
        index.write(json.dumps({"file": file, **row}) + "\n")
    index.flush()
    count += sum(len(row["ids"]) for row in batch)
    at = end
    if count and at % 50 < len(batch):
        rate = count / (time.time() - began)
        print(f"{at}/{len(rows)} sequences, {rate:.0f} tokens a second", flush=True)
print("done", flush=True)
