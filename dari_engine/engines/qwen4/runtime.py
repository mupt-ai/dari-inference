"""The HTTP contract (see dari_engine/server.py) over the Qwen4 engine: one
request at a time, greedy decoding with the checkpoint's draft head and,
where one is given, a DFlash draft model."""

import json

import mlx.core as mx

from .chat import Tokenizer, assistant_events, effort_of, render
from .decode import Decoder
from .dflash import _VOCAB_NARROW, DFlash
from .model import CHUNK, Head, Model
from .weights import from_mlx, resident


class Runtime:
    # Draft-head tokens a round at most: as many as the head was trained to
    # draft. How many of them a round verifies is the head's own call
    # (`Decoder.SURE`, `Decoder.MORE`).
    DRAFTS = 3

    def __init__(self, snapshot, context_window, draft=None):
        """`draft` is the snapshot directory of a DFlash 2 draft model for
        this checkpoint (the layout of RadixArk/Qwen4-35B-A3B-Dflash2)."""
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
        self.flash = DFlash(draft, self.model) if draft else None
        self.tools, self.thinking, self.opening = {}, False, 0
        self.decoder = self.fresh()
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
        if self.flash:
            # A round with the draft model verifies a tree of one to TREE_ROWS
            # rows, and commits any path through it: compile each count now.
            state, window = self.decoder.state, self.decoder.drafting[1]
            self.flash.tree(
                window, hello[0], Decoder.TREE_ROWS, Decoder.ROUND_COST, recent=(hello[0],)
            )
            self.flash.tree(
                window,
                hello[0],
                Decoder.TREE_ROWS,
                Decoder.ROUND_COST,
                recent=(_VOCAB_NARROW,),
            )
            self.flash.tree(window, hello[0], Decoder.TREE_ROWS, Decoder.ROUND_COST)
            for rows in range(1, Decoder.TREE_ROWS + 1):
                parents = [-1] + [(i - 1) // 2 for i in range(1, rows)]
                pending = self.model.forward(
                    state, (hello * rows)[:rows], parents, taps=self.flash.layer_ids
                )
                after = pending.commit([0])
                del pending
                mx.eval([v for s in after.layers for v in s.values()])
        self.decoder = self.fresh()

    def fresh(self):
        # With a draft model the head stays: a round goes to whichever has
        # lately yielded more. The draft model is far ahead on code and
        # lists, the head on tool calls and, where a row is dear, on prose.
        return Decoder(self.model, self.head, self.DRAFTS, self.flash)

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

