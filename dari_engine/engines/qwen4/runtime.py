"""The HTTP contract (see dari_engine/server.py) over the Qwen4 engine: one
request at a time, greedy decoding with the checkpoint's draft head."""

import json

from .chat import Tokenizer, assistant_events, effort_of, render
from ..inkling.matrix_device import matrix_accelerator
from .decode import Decoder
from .model import CHUNK, Head, Model
from .weights import from_mlx, resident


class Runtime:
    # Draft-head tokens verified a round. A second one pays where a verified
    # row is cheap next to a round (M5) and the text is predictable, as an
    # agent's tool calls are; elsewhere it costs more than it is kept.
    DRAFTS = 2 if matrix_accelerator() else 1

    def __init__(self, snapshot, context_window):
        config = json.loads((snapshot / "config.json").read_text())
        maximum = config["text_config"]["max_position_embeddings"]
        if not 1 <= context_window <= maximum:
            raise SystemExit(
                f"--context-window must be between 1 and {maximum:,} tokens"
            )
        self.model_max_length = maximum
        self.context_window = context_window
        self.temperature = 0  # Greedy unless a request asks for more.
        self.cached_tokens = 0  # Of the last prompt, tokens not read again.
        self.tokenizer = Tokenizer(snapshot)
        text, tensors = from_mlx(snapshot)
        resident(tensors)
        self.model = Model(text, tensors)
        self.head = Head(self.model, tensors)
        self.tools, self.thinking, self.opening = {}, False, 0
        self.decoder = Decoder(self.model, self.head, self.DRAFTS)
        # The first prompt chunks and decoding rounds compile their kernels
        # and take several seconds each: a few chunks of any text now, so that
        # the first request does not wait for them.
        hello = self.tokenizer.encode("Hello")
        ids = hello * (2 * CHUNK // len(hello) + 40)
        list(self.generate(ids, 8))
        # A turn adds some tokens to the last, and kernels that take a few
        # rows are compiled for each count: every count now, not a tenth of
        # a second in the first turns that happen to add it.
        for more in range(1, 16):
            ids = ids + (hello * more)[:more]
            list(self.generate(ids, 1))
        self.decoder = Decoder(self.model, self.head, self.DRAFTS)

    def prompt(self, messages, tools, effort=None):
        effort = effort_of(effort)
        # The parser reads the declared tools' parameter types, and whether
        # the prompt left the think block open.
        self.tools = {
            t["function"]["name"]: t["function"].get("parameters", {}).get(
                "properties", {}
            )
            for t in tools
        }
        self.thinking = effort != "off"
        # What every conversation with these tools and system messages starts
        # with: the engine keeps the state after it for the next one.
        lead = 0
        while lead < len(messages) and messages[lead]["role"] == "system":
            lead += 1
        opening = render(messages[:lead], tools, effort, reply=False)
        self.opening = len(self.tokenizer.ids(opening))
        return self.tokenizer.ids(render(messages, tools, effort))

    def encode_raw(self, prompt):
        self.tools, self.thinking, self.opening = {}, False, 0
        return self.tokenizer.encode(prompt)

    def generate(self, ids, limit, temperature=0.0):
        # The decoder keeps what it read: a prompt that continues it (the next
        # turn of a conversation) reads only the new tokens.
        decoder = self.decoder
        decoder.start(ids, temperature, self.opening)
        self.cached_tokens = decoder.reused
        yield from decoder.tokens(limit, temperature)

    def events(self, ids, limit, temperature, tool_names):
        tools = {name: self.tools.get(name, {}) for name in tool_names}
        return assistant_events(
            self.tokenizer,
            self.generate(ids, limit, temperature),
            tools,
            limit,
            self.thinking,
        )

    def rest(self):
        pass  # The decoder keeps the last conversation's state.

