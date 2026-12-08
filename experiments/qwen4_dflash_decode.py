"""Qwen4 decoding with a DFlash 2 draft model against the checkpoint's own
draft head, and with both: tokens a second, tokens a round and milliseconds a
round.

    python -m experiments.qwen4_dflash_decode SNAPSHOT DRAFTER [NEW] [SURE,...]

Decodes NEW tokens (default 256) greedily after a coding prompt over a source
file, a prose prompt, a list and an agent's turn after two tool results, with
the draft head (as served) and with
the draft model at each SURE (the decoder's threshold for verifying a drafted
row; default the decoder's own). `first_diff` is where the text first differs
from the draft head's, `null` when it does not.
"""

import json
import sys
import time
from pathlib import Path

import mlx.core as mx

from dari_engine.engines.qwen4.chat import Tokenizer, render
from dari_engine.engines.qwen4.decode import Decoder
from dari_engine.engines.qwen4.dflash import DFlash
from dari_engine.engines.qwen4.model import Head, Model
from dari_engine.engines.qwen4.runtime import Runtime
from dari_engine.engines.qwen4.weights import from_mlx, resident

mx.set_cache_limit(1 << 30)
snapshot, drafter = sys.argv[1:3]
new = int(sys.argv[3]) if len(sys.argv) > 3 else 256
levels = (
    [float(v) for v in sys.argv[4].split(",")] if len(sys.argv) > 4 else [Decoder.SURE]
)
config, tensors = from_mlx(snapshot)
resident(tensors)
model = Model(config, tensors)
head = Head(model, tensors)
flash = DFlash(drafter, model)
tokenizer = Tokenizer(snapshot)
source = Path(__file__).resolve().parents[1] / "dari_engine/engines/qwen4/streams.py"

def tool(name, description, *parameters):
    properties = {name: {"type": "string"} for name in parameters}
    schema = {"type": "object", "properties": properties, "required": list(parameters)}
    return {
        "type": "function",
        "function": {"name": name, "description": description, "parameters": schema},
    }


def call(name, **arguments):
    function = {"name": name, "arguments": arguments}
    return {
        "role": "assistant",
        "content": "",
        "tool_calls": [{"id": "call", "type": "function", "function": function}],
    }


def user(text):
    return [{"role": "user", "content": text}]


TOOLS = [
    tool("list_dir", "List a directory.", "path"),
    tool("read_file", "Read a file.", "path"),
    tool("grep", "Search files for a regular expression.", "pattern", "path"),
]
FILES = "\n".join(sorted(path.name for path in source.parent.iterdir()))
# Each a conversation and the tools it declares.
PROMPTS = {
    "code": user(
        "Here is a Python module:\n\n```python\n"
        + source.read_text()
        + "```\n\nRewrite `wide` so that it also returns the normalized streams, and "
        "give `mix` a docstring that says what each launch computes. Show both functions."
    ),
    "prose": user(
        "Write a detailed, plain-English explanation of how a city's water "
        "supply gets from a reservoir to a kitchen tap, step by step."
    ),
    "list": user(
        "List at least 100 different common English nouns, numbered, one per "
        "line. Start now."
    ),
    # An agent mid-task: its next turns are tool calls, then an answer.
    "agent": [
        {
            "role": "system",
            "content": "You are a coding agent. Inspect the repository with the "
            "tools before you answer.",
        },
        *user(
            "Explain how the stream mixes are computed for a prompt chunk, and "
            "where the kernels live."
        ),
        call("list_dir", path="dari_engine/engines/qwen4"),
        {"role": "tool", "content": FILES},
        call("read_file", path="dari_engine/engines/qwen4/streams.py"),
        {"role": "tool", "content": source.read_text()},
    ],
}


def decode(prompt, **draft):
    decoder = Decoder(model, **draft)
    decoder.start(prompt)
    start = time.perf_counter()
    out = list(decoder.tokens(new))
    seconds = time.perf_counter() - start
    rounds = max(decoder.rounds, 1)
    return out, {
        "tok_s": round(len(out) / seconds, 1),
        "tokens_a_round": round(len(out) / rounds, 2),
        "rows_a_round": round(decoder.drafted / rounds + 1, 2),
        "ms_a_round": round(1000 * seconds / rounds, 1),
    }


for name, messages in PROMPTS.items():
    tools = TOOLS if name == "agent" else []
    prompt = tokenizer.ids(render(messages, tools, "off"))
    decode(prompt, head=head, drafts=Runtime.DRAFTS)  # The kernels' first use.
    reference, stats = decode(prompt, head=head, drafts=Runtime.DRAFTS)
    row = {"prompt": name, "tokens": len(prompt), "draft": f"head-{Runtime.DRAFTS}"}
    print(json.dumps(row | stats), flush=True)
    decode(prompt, flash=flash)
    for level in levels:
        Decoder.SURE = level
        for label, draft in (
            ("dflash", {"flash": flash}),
            ("both", {"flash": flash, "head": head, "drafts": Runtime.DRAFTS}),
        ):
            out, stats = decode(prompt, **draft)
            differ = (i for i, (a, b) in enumerate(zip(out, reference)) if a != b)
            row = {"prompt": name, "draft": f"{label} sure {level}"}
            print(
                json.dumps(row | stats | {"first_diff": next(differ, None)}), flush=True
            )
