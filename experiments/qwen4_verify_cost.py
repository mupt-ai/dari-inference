"""What a forward over R rows costs, after a real prompt: the price of verifying
a chain of drafts or a tree of them.

    python -m experiments.qwen4_verify_cost SNAPSHOT PROMPT_IDS.json [PROMPT_TOKENS]

Prints one JSON line per row count: milliseconds for the forward with its
logits and the commit of a full chain, best of several, for a chain and for a
tree of the same rows (each row's parent is the row at half its index).
"""

import json
import sys
import time

import mlx.core as mx
import numpy as np

from dari_engine.engines.qwen4.model import Model
from dari_engine.engines.qwen4.weights import from_mlx

mx.set_cache_limit(1 << 30)
with open(sys.argv[2]) as f:
    prompt = json.load(f)[: int(sys.argv[3]) if len(sys.argv) > 3 else None]
config, tensors = from_mlx(sys.argv[1])
model = Model(config, tensors)
state, logits = model.prefill(model.state(), prompt)
mx.eval(logits)
rng = np.random.default_rng(0)


def timed(rows, parents):
    best = 1e9
    for _ in range(8):
        tokens = rng.integers(1000, 200000, rows).tolist()
        start = time.perf_counter()
        pending = model.forward(state, tokens, parents)
        path = [0]
        while True:  # a root-to-leaf path: the first child at each level
            kids = [i for i, p in enumerate(parents) if p == path[-1]]
            if not kids:
                break
            path.append(kids[0])
        new = pending.commit(path)
        mx.eval(pending.logits, [v for s in new.layers for v in s.values()])
        best = min(best, time.perf_counter() - start)
    return round(best * 1e3, 1)


for rows in (1, 2, 4, 8, 16):
    chain = [i - 1 for i in range(rows)]
    tree = [-1] + [(i - 1) // 2 for i in range(1, rows)]
    print(
        json.dumps(
            {
                "rows": rows,
                "context": state.pos,
                "chain_ms": timed(rows, chain),
                "tree_ms": timed(rows, tree),
            }
        ),
        flush=True,
    )
