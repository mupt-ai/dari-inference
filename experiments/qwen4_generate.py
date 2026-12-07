"""Greedy decoding speed on an MLX snapshot, plain and with the checkpoint's
draft head verified a block at a time.

    python -m experiments.qwen4_generate SNAPSHOT PROMPT_IDS.json 96 0 2 3 5

The trailing numbers are drafts per round (0 = one token per forward). Prints
the token ids as JSON (the same for every setting); tokenize and decode with
the publisher's tokenizer.
"""

import json
import sys
import time

import mlx.core as mx

from dari_engine.engines.qwen4.decode import Decoder
from dari_engine.engines.qwen4.model import Head, Model
from dari_engine.engines.qwen4.weights import from_mlx, resident

WARM = 8  # Tokens decoded before timing: the first rounds compile kernels.
# Freed buffers of every size a growing context passes through otherwise
# stay cached: 14 GB of them after a 3K prompt, enough to swap a 48 GB Mac.
mx.set_cache_limit(1 << 30)
snapshot, count = sys.argv[1], int(sys.argv[3])
with open(sys.argv[2]) as f:
    prompt = json.load(f)
config, tensors = from_mlx(snapshot)
resident(tensors)
model = Model(config, tensors)
head = Head(model, tensors)

reference = None
for drafts in [int(n) for n in sys.argv[4:]] or [0, 3]:
    decoder = Decoder(model, head if drafts else None, drafts)
    start = time.perf_counter()
    decoder.start(prompt)
    prefill = time.perf_counter() - start
    out = list(decoder.tokens(WARM))
    decoder.rounds = decoder.drafted = decoder.kept = 0
    start = time.perf_counter()
    timed = list(decoder.tokens(count))
    seconds = time.perf_counter() - start
    out += timed
    if reference is None:
        reference = out
        print(json.dumps(out))
    report = {
        "drafts": drafts,
        "prefill_s": round(prefill, 2),
        "tokens_per_s": round(len(timed) / seconds, 1),
        "tokens_per_round": round(len(timed) / decoder.rounds, 2),
        "drafts_kept": round(decoder.kept / max(decoder.drafted, 1), 3),
        "ms_per_round": round(seconds / decoder.rounds * 1e3, 1),
        "same_tokens": out[: len(reference)] == reference[: len(out)],
        "peak_memory_gb": round(mx.get_peak_memory() / 2**30, 2),
    }
    print(json.dumps(report), file=sys.stderr)
