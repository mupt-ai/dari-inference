"""Where a verification block's time goes, by its rows and by part of the model.

    python -m experiments.qwen4_verify_parts SNAPSHOT [ROWS,...]

Reads a coding prompt, then times the forward over the next 1, 2, ... rows
with its picks and the commit of the whole chain (`ms`, best of eight), and
the same with each part evaluated where it is built (the stream mixes, the
DeltaNet layers, the attention layers, the experts, the n-gram table, the
stream writes). Evaluating a part alone waits for the GPU 240 times a
forward, so the parts sum to well over `ms`: read their shares and how they
grow with the rows, not the sum.
"""

import collections
import json
import sys
import time
from pathlib import Path

import mlx.core as mx

from dari_engine.engines.qwen4.chat import Tokenizer, render
from dari_engine.engines.qwen4.model import CHUNK, Model
from dari_engine.engines.qwen4.weights import from_mlx, resident

PARTS = ("_mix", "_delta", "_attention", "_moe", "_ple", "_write")

mx.set_cache_limit(1 << 30)
config, tensors = from_mlx(sys.argv[1])
resident(tensors)
model = Model(config, tensors)
counts = [
    int(n) for n in (sys.argv[2] if len(sys.argv) > 2 else "1,2,4,6,8,16").split(",")
]
tokenizer = Tokenizer(sys.argv[1])
source = (
    Path(__file__).resolve().parents[1] / "dari_engine/engines/qwen4/delta.py"
).read_text()
ask = (
    "Here is a Python module:\n\n" + source + "\nRewrite `rows` so that it takes trees."
)
prompt = tokenizer.ids(render([{"role": "user", "content": ask}], [], "off"))
after = tokenizer.encode(
    "def rows(S, history, back, conv, z, beta, cum, within, norm, dims, ends):"
)


def arrays(state):
    return [v for s in state.layers for v in s.values() if isinstance(v, mx.array)]


state = model.state()
model.expect(state, prompt)
for at in range(0, len(prompt), CHUNK):
    chunk = prompt[at : at + CHUNK]
    pending = model.forward(state, chunk, last=True)
    state = pending.commit(range(len(chunk)))
    logits = pending.logits
    del pending
    mx.eval(logits, arrays(state))
whole = {name: getattr(model, name) for name in PARTS}
spent = collections.defaultdict(float)


def alone(name):
    def run(*args, **kwargs):
        start = time.perf_counter()
        out = whole[name](*args, **kwargs)
        mx.eval(out)
        spent[name] += time.perf_counter() - start
        return out

    return run


def block(rows):
    start = time.perf_counter()
    pending = model.forward(state, after[:rows])
    picks = mx.argmax(pending.logits, axis=-1)
    mx.eval(picks, pending.streams, arrays(pending.commit(range(rows))))
    return time.perf_counter() - start


for rows in counts:
    for name in PARTS:
        setattr(model, name, whole[name])
    for _ in range(3):
        block(rows)
    best = min(block(rows) for _ in range(8))
    for name in PARTS:
        setattr(model, name, alone(name))
    block(rows)
    spent.clear()
    for _ in range(5):
        block(rows)
    parts = {name[1:]: round(200 * spent[name], 1) for name in PARTS}
    row = {"rows": rows, "context": state.pos, "ms": round(1000 * best, 1)}
    print(json.dumps(row | parts), flush=True)
