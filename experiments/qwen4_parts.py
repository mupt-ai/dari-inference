"""Where a prompt chunk's time goes, by part of the model.

    python -m experiments.qwen4_parts SNAPSHOT [TOKENS]

Reads TOKENS random tokens (default 4096) chunk by chunk and prints, per
chunk, the milliseconds spent in the stream mixes, the DeltaNet layers, the
attention layers, the experts, the n-gram table and the stream writes. Each
part is evaluated where it is built, which the engine does not do, so the
total runs a little over a chunk's real time: read the shares, not the sum.
"""

import collections
import sys
import time

import mlx.core as mx
import numpy as np

from dari_engine.engines.qwen4.decode import Decoder
from dari_engine.engines.qwen4.model import CHUNK, Model
from dari_engine.engines.qwen4.weights import from_mlx, resident

PARTS = ("_mix", "_delta", "_attention", "_moe", "_ple", "_write")

mx.set_cache_limit(1 << 30)
config, tensors = from_mlx(sys.argv[1])
resident(tensors)
model = Model(config, tensors)
count = int(sys.argv[2]) if len(sys.argv) > 2 else 4096
rng = np.random.default_rng()
vocab = model.embed.shape[0]
Decoder(model).start(rng.integers(0, vocab, 2 * CHUNK).tolist())  # compiles
spent = collections.defaultdict(float)


def timed(name):
    part = getattr(model, name)

    def run(*args, **kwargs):
        start = time.perf_counter()
        out = part(*args, **kwargs)
        mx.eval(out)
        spent[name] += time.perf_counter() - start
        return out

    setattr(model, name, run)


for name in PARTS:
    timed(name)
prompt = rng.integers(0, vocab, count).tolist()
state = model.state()
model.expect(state, prompt)
print(f"chunks of {CHUNK}; ms per chunk")
for at in range(0, count, CHUNK):
    chunk = prompt[at : at + CHUNK]
    spent.clear()
    start = time.perf_counter()
    pending = model.forward(state, chunk, last=True)
    state = pending.commit(range(len(chunk)))
    logits = pending.logits
    del pending
    arrays = [v for s in state.layers for v in s.values() if isinstance(v, mx.array)]
    mx.eval(logits, *arrays)
    total = time.perf_counter() - start
    parts = "  ".join(f"{name[1:]} {spent[name] * 1e3:.0f}" for name in PARTS)
    print(f"at {at:5d}: total {total * 1e3:5.0f}  {parts}", flush=True)
