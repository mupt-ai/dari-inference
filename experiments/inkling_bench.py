"""llama-bench's two tests on the Inkling engine, printed as its table.

    python -m experiments.inkling_bench SNAPSHOT [-p 512] [-n 128] [-r 5]

As in llama-bench, `pp512` reads 512 random tokens into an empty context and
`tg128` runs 128 forwards of one token each; both are tokens a second, the
mean and standard deviation of `-r` repetitions after one untimed warm-up.
Run `llama-bench -m MODEL.gguf -p 512 -n 128` on the same machine for the
other side. `-p` and `-n` take comma-separated lists.

The `tg128+draft` row is this engine's default greedy decoding (drafts and
copies, verified by the model), which llama-bench has no test for: it
continues the tokens of `--prompt IDS.json`, so its speed depends on how
predictable that text is.
"""

import argparse
import json
import statistics
import time
from pathlib import Path

import numpy as np

from dari_engine.engines.inkling.backend import load

sizes = lambda text: [int(n) for n in text.split(",") if n]
parser = argparse.ArgumentParser()
parser.add_argument("snapshot", type=Path)
parser.add_argument("-p", type=sizes, default=[512])
parser.add_argument("-n", type=sizes, default=[128])
parser.add_argument("-r", type=int, default=5)
parser.add_argument("--weights", default="4bit")
parser.add_argument("--prompt", default="experiments/engine_matrix/ids4k.json")
args = parser.parse_args()

runtime = load(args.snapshot, max(*args.p, 8192), args.weights)
with open(args.prompt) as f:
    prompt = json.load(f)
# Random tokens of ordinary text: a marker or an image cell is not a token
# the model reads as one.
words = sorted(set(prompt[len(prompt) // 4 : -len(prompt) // 4]))
rng = np.random.default_rng()
random = lambda count: rng.choice(words, count).tolist()


def read(count):
    start = time.perf_counter()
    next(runtime.generate(random(count), 1, 0.0))
    return count / (time.perf_counter() - start)


def generate(count, ids=None, depth=0):
    runtime.depth = depth
    tokens = runtime.generate(ids or random(1), count + 1, 0.0)
    next(tokens)
    start = time.perf_counter()
    sent = sum(1 for _ in tokens)
    return sent / (time.perf_counter() - start)


tests = [(f"pp{count}", read, (count,)) for count in args.p]
tests += [(f"tg{count}", generate, (count,)) for count in args.n]
tests += [(f"tg{count}+draft", generate, (count, prompt, None)) for count in args.n]

name = f"{args.snapshot.resolve().parent.parent.name.split('--')[-1]} {args.weights}"
print("| model | backend | test | t/s |")
print("| --- | --- | ---: | ---: |")
for label, run, inputs in tests:
    run(*inputs)
    rates = [run(*inputs) for _ in range(args.r)]
    spread = statistics.stdev(rates) if len(rates) > 1 else 0.0
    print(
        f"| {name} | dari-inference (Metal) | {label} "
        f"| {statistics.mean(rates):.2f} ± {spread:.2f} |",
        flush=True,
    )
