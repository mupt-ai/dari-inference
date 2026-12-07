"""llama-bench's two tests on an MLX snapshot, printed as its table.

    python -m experiments.qwen4_bench SNAPSHOT [-p 512] [-n 128] [-r 5]

As in llama-bench, `pp512` reads 512 random tokens into an empty context and
`tg128` runs 128 forwards of one token each from an empty context; both are
tokens a second, the mean and standard deviation of `-r` repetitions after
one untimed warm-up. Run `llama-bench -m MODEL.gguf -p 512 -n 128` on the
same machine for the other side. `-p` and `-n` take comma-separated lists.

The `tg128+draft` row is this engine's default decoding (the checkpoint's
draft head, verified by the model), which llama-bench has no test for: it
is greedy text after the tokens of `--prompt IDS.json`, so its speed depends
on how predictable that text is.
"""

import argparse
import json
import statistics
import time
from pathlib import Path

import mlx.core as mx
import numpy as np

from dari_engine.engines.qwen4 import decode
from dari_engine.engines.qwen4.decode import Decoder
from dari_engine.engines.qwen4.model import Head, Model
from dari_engine.engines.qwen4.runtime import Runtime
from dari_engine.engines.qwen4.weights import from_mlx, resident

sizes = lambda text: [int(n) for n in text.split(",") if n]
parser = argparse.ArgumentParser()
parser.add_argument("snapshot")
parser.add_argument("-p", type=sizes, default=[512])
parser.add_argument("-n", type=sizes, default=[128])
parser.add_argument("-r", type=int, default=5)
parser.add_argument("--prompt")
parser.add_argument("--chunk", type=int, help="tokens a prompt is read at a time")
args = parser.parse_args()
if args.chunk:
    decode.CHUNK = args.chunk

mx.set_cache_limit(1 << 30)
config, tensors = from_mlx(args.snapshot)
resident(tensors)
model = Model(config, tensors)
head = Head(model, tensors)
vocab = model.embed.shape[0]
rng = np.random.default_rng()
random = lambda count: rng.integers(0, vocab, count).tolist()


def read(count):
    decoder = Decoder(model)
    prompt = random(count)
    start = time.perf_counter()
    decoder.start(prompt)
    return count / (time.perf_counter() - start)


def generate(count, prompt=None, drafts=0):
    decoder = Decoder(model, head if drafts else None, drafts)
    decoder.start(prompt or random(1))
    start = time.perf_counter()
    sent = len(list(decoder.tokens(count)))
    return sent / (time.perf_counter() - start)


tests = [(f"pp{count}", read, (count,)) for count in args.p]
tests += [(f"tg{count}", generate, (count,)) for count in args.n]
if args.prompt:
    with open(args.prompt) as f:
        prompt = json.load(f)
    tests += [
        (f"tg{count}+draft", generate, (count, prompt, Runtime.DRAFTS))
        for count in args.n
    ]

name = Path(args.snapshot).resolve().parent.parent.name.split("--")[-1]
size = sum(f.stat().st_size for f in Path(args.snapshot).glob("*.safetensors"))
print("| model | size | backend | test | t/s |")
print("| --- | ---: | --- | ---: | ---: |")
for label, run, inputs in tests:
    run(*inputs)
    rates = [run(*inputs) for _ in range(args.r)]
    spread = statistics.stdev(rates) if len(rates) > 1 else 0.0
    print(
        f"| {name} | {size / 2**30:.2f} GiB | dari-inference (Metal) | {label} "
        f"| {statistics.mean(rates):.2f} ± {spread:.2f} |",
        flush=True,
    )
print(f"peak memory {mx.get_peak_memory() / 2**30:.1f} GiB")
