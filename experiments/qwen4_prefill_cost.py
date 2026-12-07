"""What reading a prompt costs per forward of 32 or 64 rows, with products in
float32 (the default) and in half precision (`weights.WIDE`), and how far the
half-precision logits move.

    python -m experiments.qwen4_prefill_cost SNAPSHOT

Prints one JSON line per setting: milliseconds and tokens/s for the best of
four forwards, max |logit diff| to the float32 run, and top-1 agreement.
"""

import json
import sys
import time

import mlx.core as mx
import numpy as np

from dari_engine.engines.qwen4 import weights
from dari_engine.engines.qwen4.model import Model
from dari_engine.engines.qwen4.weights import from_mlx

mx.set_cache_limit(1 << 30)
config, tensors = from_mlx(sys.argv[1])
model = Model(config, tensors)
rng = np.random.default_rng(0)
state, _ = model.prefill(model.state(), rng.integers(1000, 200000, 600).tolist())
reference = {}
for tag, wide, dtype in (
    ("float32", 1 << 30, mx.bfloat16),
    ("bfloat16", 1, mx.bfloat16),
    ("float16", 1, mx.float16),
):
    weights.WIDE, weights.WIDE_DTYPE = wide, dtype
    for rows in (32, 64):
        tokens = (
            rng.integers(1000, 200000, rows).tolist()
            if rows not in reference
            else reference[rows][0]
        )
        best = 1e9
        for _ in range(4):
            start = time.perf_counter()
            pending = model.forward(state, tokens)
            new = pending.commit(range(rows))
            mx.eval(pending.logits, [v for s in new.layers for v in s.values()])
            best = min(best, time.perf_counter() - start)
        logits = np.array(pending.logits)
        reference.setdefault(rows, (tokens, logits))
        base = reference[rows][1]
        print(
            json.dumps(
                {
                    "products": tag,
                    "rows": rows,
                    "ms": round(best * 1e3, 1),
                    "tokens_per_s": round(rows / best),
                    "max_logit_diff": round(float(np.abs(logits - base).max()), 3),
                    "top1_agree": round(
                        float((logits.argmax(-1) == base.argmax(-1)).mean()), 3
                    ),
                }
            ),
            flush=True,
        )
