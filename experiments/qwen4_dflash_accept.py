"""How many tokens a DFlash 2 draft would get accepted per round on Qwen4, for
each reading of what its "target features" are.

    python -m experiments.qwen4_dflash_accept SNAPSHOT DRAFTER PROMPT_IDS.json [NEW] [STRIDE]

Decodes NEW tokens (default 256) greedily after the prompt, reads the whole
text again keeping the streams after the layers the draft taps (and the ones
before them), then at every STRIDE-th position of the answer lets the draft
propose a block after the token there and counts the drafts that equal the
target's own continuation, plus the target's token after them: the tokens a
greedy round would yield (mean accepted length, AL). Prints one JSON line per
reading of the features, causal and bidirectional blocks, with and without
the selector.

With RadixArk/Qwen4-35B-A3B-Dflash2 on this engine (M4 Pro, 256 tokens after
the 3.4K benchmark prompts, every position) the features are the read each
tapped layer's streams get as the NEXT layer's attention input: per layer L
in [19, 23, 27, 31, 35], the hyper-connection read of layer L + 1 from the
streams after L. AL with 7 drafts: code 4.64, prose 2.84 (the publisher's
HumanEval 4.93, MT-Bench 3.01). The mean of the streams after L gives 3.02
and 2.11, a single stream 1.1 to 1.6, the read of layer L itself 1.7 to 2.1.
Causal and bidirectional blocks score alike; the selector adds 0.5 on code.
"""

import json
import sys
import time

import mlx.core as mx
import numpy as np

from dari_engine.engines.qwen4.decode import Decoder
from dari_engine.engines.qwen4.dflash import DFlash
from dari_engine.engines.qwen4.model import CHUNK, Head, Model
from dari_engine.engines.qwen4.weights import from_mlx

mx.set_cache_limit(1 << 30)
snapshot, drafter_path, prompt_path = sys.argv[1:4]
new = int(sys.argv[4]) if len(sys.argv) > 4 else 256
stride = int(sys.argv[5]) if len(sys.argv) > 5 else 1
prompt = json.load(open(prompt_path))
config, tensors = from_mlx(snapshot)
model = Model(config, tensors)
decoder = Decoder(model, Head(model, tensors), 2)
decoder.start(prompt)
text = prompt + list(decoder.tokens(new))
del decoder

flash = DFlash(drafter_path, model)
H, B, W = model.hidden, flash.block, flash.window
ids = flash.layer_ids
wanted = sorted({i for L in ids for i in (L - 1, L)})
start = max(0, len(prompt) - W)  # The first position any block reads.
kept = {L: [] for L in wanted}
state = model.state()
for i in range(0, len(text), CHUNK):
    chunk = text[i : i + CHUNK]
    pending = model.forward(state, chunk, last=True, taps=wanted)
    state = pending.commit(range(len(chunk)))
    lo = max(0, start - i)
    for L in wanted:
        if lo < len(chunk):
            kept[L].append(pending.taps[L][lo:])
    mx.eval(pending.logits, [v for s in state.layers for v in s.values()], *[kept[L][-1] for L in wanted if kept[L]])
after = {L: mx.concatenate(v) for L, v in kept.items()}  # streams after layer L
del kept, state


def mean(h):
    return h.reshape(h.shape[0], 4, H).mean(axis=1)


def stream(k):
    return lambda h: h.reshape(h.shape[0], 4, H)[:, k]


def read(L, part):
    return lambda h: model._mix(model.layers[L][part], h)[0]


readings = {  # The first is the one that works (see the module docstring).
    "attention read of L+1 (after L)": lambda L: read(L + 1, "attn_hc")(after[L]),
    "mean of streams after L": lambda L: mean(after[L]),
    "mean of streams after L-1": lambda L: mean(after[L - 1]),
    **{f"stream {k} after L": (lambda k: lambda L: stream(k)(after[L]))(k) for k in range(4)},
    "attention read of L (after L-1)": lambda L: read(L, "attn_hc")(after[L - 1]),
}
anchors = list(range(len(prompt), len(text) - B, stride))


def accepted(context, select=True):
    """Mean tokens a round yields when it verifies 1, 2, ... B - 1 drafts."""
    total = np.zeros(B - 1)
    for p in anchors:
        lo = max(0, p - W - start)
        window = [(k[:, :, lo : p - start], v[:, :, lo : p - start]) for k, v in context]
        drafts = flash.propose(window, p, text[p], select=select)
        good = 0
        while good < len(drafts) and drafts[good] == text[p + 1 + good]:
            good += 1
        total += np.minimum(good, np.arange(1, B)) + 1
    return total / len(anchors)


variants = [(True, True), (False, True), (True, False)]
for name, reading in readings.items():
    features = mx.concatenate([reading(L) for L in ids], axis=1)
    context = flash.context(features, start)
    mx.eval(context)
    for causal, select in variants if name == list(readings)[0] else variants[:1]:
        flash.causal = causal
        t = time.perf_counter()
        al = accepted(context, select)
        print(
            json.dumps(
                {
                    "features": name,
                    "causal": causal,
                    "selector": select,
                    "AL": round(float(al[-1]), 3),
                    "AL_by_drafts": [round(float(a), 2) for a in al],
                    "anchors": len(anchors),
                    "s": round(time.perf_counter() - t, 1),
                }
            ),
            flush=True,
        )
    flash.causal = True

# The draft's own cost for a block, at the 2,048-key window.
features = mx.concatenate([readings[next(iter(readings))](L) for L in ids], axis=1)
context = [(k[:, :, -W:], v[:, :, -W:]) for k, v in flash.context(features, start)]
mx.eval(context)
p = len(text) - B
for _ in range(3):
    flash.propose(context, p, text[p])
best = 1e9
for _ in range(10):
    t = time.perf_counter()
    flash.propose(context, p, text[p])
    best = min(best, time.perf_counter() - t)
print(json.dumps({"draft_ms": round(best * 1e3, 2)}), flush=True)
