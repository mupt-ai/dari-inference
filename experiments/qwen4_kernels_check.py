"""How far the Metal kernels move the logits from plain MLX operations on a
real snapshot: the same prompt through both, in chunks and row by row.

    python -m experiments.qwen4_kernels_check SNAPSHOT PROMPT_IDS.json

On a prompt of a thousand tokens or more expect top-1 agreement of 0.95 to
1.0 and a max logit difference of several units, not 1e-4: the runs sum in
different orders, and about one routing in 60,000 picks another expert
where two are tied at the router's cutoff, after which the states differ by
a few percent. Up to a few hundred tokens they agree to 1e-4.
"""

import json
import sys

import mlx.core as mx
import numpy as np

from dari_engine.engines.qwen4 import experts, model, streams
from dari_engine.engines.qwen4.weights import Packed, from_mlx


def plain_lin(x, w):
    if isinstance(w, Packed):
        return mx.quantized_matmul(
            x, w.weight, w.scales, w.biases, True, w.group, w.bits
        )
    return x @ mx.swapaxes(w, -1, -2)


LAST = 128  # Positions compared: all of them is 3.4 GB of logits per run.


def logits(net, prompt, chunk):
    """Logits of the last LAST positions, the prompt read `chunk` rows at a time."""
    state, rows = net.state(), []
    for i in range(0, len(prompt), chunk):
        pending = net.forward(state, prompt[i : i + chunk])
        state = pending.commit(range(len(pending.tokens)))
        if i + chunk > len(prompt) - LAST:
            keep = max(0, len(prompt) - LAST - i)
            rows.append(np.array(pending.logits[keep:]))
        else:
            mx.eval([v for layer in state.layers for v in layer.values()])
    return np.concatenate(rows)[-LAST:]


with open(sys.argv[2]) as f:
    prompt = json.load(f)
config, tensors = from_mlx(sys.argv[1])
net = model.Model(config, tensors)
fast = {chunk: logits(net, prompt, chunk) for chunk in (1, 8, 32)}
experts.fits = streams.fits = lambda *a: False
model.lin = plain_lin
plain = logits(net, prompt, 1)
for chunk, got in fast.items():
    p = np.exp(plain - plain.max(-1, keepdims=True))
    p /= p.sum(-1, keepdims=True)
    q = got - got.max(-1, keepdims=True)
    q = q - np.log(np.exp(q).sum(-1, keepdims=True))
    kl = (p * (np.log(p + 1e-30) - q)).sum(-1)
    print(
        f"rows per forward {chunk:2d}: max |logit diff| {np.abs(got - plain).max():.4f}"
        f"  (logit scale {np.abs(plain).mean():.2f})  top-1 agree {(got.argmax(-1) == plain.argmax(-1)).mean():.3f}"
        f"  KL mean {kl.mean():.2e} max {kl.max():.2e}"
    )
