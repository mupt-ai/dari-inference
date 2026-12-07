"""Greedy decoding that verifies drafted tokens a block at a time.

A round drafts a few tokens with the checkpoint's draft head, runs the model
once over the pending token and the drafts, keeps the drafts the model agrees
with, and takes the model's own pick after them. The tokens are those of
decoding one at a time, up to rounding: a product of several rows sums in a
different order than one of a single row, and where two experts are tied at
the router's cutoff the other one can get picked, which moves the state by a
few percent. That happens about once in 60,000 routings, so a verified and a
plain decode can part ways after a thousand tokens or so (they did not in the
first 128 of the runs here).
"""

import mlx.core as mx

from .model import CHUNK, ROOMY


# Conversations kept besides the current one, each with its storage (0.7 GiB
# at 16K tokens).
OTHERS = 2 if ROOMY else 1
OPENING = 1024  # From this many tokens an opening's state is worth keeping.
OPENINGS = 2  # Openings kept: side requests often differ from the main one's.
TOP_K, TOP_P = 20, 0.95  # The candidates sampling draws from (Qwen's advice).


def pick(logits, temperature):
    """One token per row of logits: the likeliest, or a draw at `temperature`
    from the TOP_K likeliest narrowed to the smallest set holding TOP_P."""
    if not temperature:
        return mx.argmax(logits, axis=-1)
    best = mx.argpartition(-logits, TOP_K - 1, axis=-1)[:, :TOP_K]
    values = mx.take_along_axis(logits, best, axis=-1)
    order = mx.argsort(-values, axis=-1)
    values = mx.take_along_axis(values, order, axis=-1)
    best = mx.take_along_axis(best, order, axis=-1)
    odds = mx.softmax(values / temperature, axis=-1)
    before = mx.cumsum(odds, axis=-1) - odds  # Mass of the candidates above.
    values = mx.where(before < TOP_P, values / temperature, -mx.inf)
    return mx.take_along_axis(
        best, mx.random.categorical(values, axis=-1)[:, None], axis=-1
    )[:, 0]


class Decoder:
    def __init__(self, model, head=None, drafts=3):
        self.model, self.head, self.drafts = model, head, drafts if head else 0
        self.rounds = self.drafted = self.kept = 0
        self.ids = []  # The tokens the state has read, in order.
        # Resumable states: (tokens read, state, draft head's state, streams).
        self.latest = self.base = ([], None, None, None)
        self.openings = []  # States after openings, the last used first.
        self.others = []  # The marks of the conversations before this one.
        self.reused = 0  # Of the last prompt, how many tokens were not read again.

    def start(self, prompt, temperature=0.0, opening=0):
        """Read the prompt; the first generated token is then pending. A
        prompt that continues what this decoder has read (the next turn of a
        conversation) reads only what is new. `opening` is how many of its
        first tokens other conversations will start with too (the system
        prompt and tools): the state after them is kept for those."""
        model, head = self.model, self.head
        # Resume from the state after the last answer, or failing that (the
        # answer reads differently in the new prompt) from the one after the
        # last prompt, or (another conversation) from where one before this
        # stood, or from the state after the opening; each holds only
        # what its tokens say.
        before = (self.latest, self.base)
        for mark in (*before, *sum(self.others, ()), *self.openings):
            ids, state, drafting, streams = mark
            if ids and 0 < len(ids) < len(prompt) and prompt[: len(ids)] == ids:
                if any(mark is kept for kept in self.openings):
                    # It stays for the conversations after, the last used first.
                    state, drafting = state.copy(), drafting and drafting.copy()
                    rest = [kept for kept in self.openings if kept is not mark]
                    self.openings = [mark, *rest]
                self.ids, self.state, self.drafting = ids, state, drafting
                self.reused, prompt = len(ids), prompt[len(ids) :]
                break
        else:
            mark = None
            self.state = model.state()
            self.drafting = head.state() if head else None
            streams, self.ids, self.reused = None, [], 0
        if not any(mark is kept for kept in before):
            # The conversation left may come back, as may the one before it;
            # the one resumed is no longer waiting.
            waiting = [
                c for c in self.others if not any(mark is kept for kept in c)
            ]
            self.others = [before, *waiting][:OTHERS]
        cut = opening - len(self.ids)  # Where the opening ends in what is left.
        if opening < OPENING or not 0 < cut < len(prompt):
            cut = 0
        self.ids = self.ids + list(prompt)
        model.expect(self.state, prompt)
        starts = [*range(0, cut, CHUNK), *range(cut, len(prompt), CHUNK)]
        for i, end in zip(starts, [*starts[1:], len(prompt)]):
            chunk = prompt[i:end]
            pending = model.forward(self.state, chunk, last=True)
            self.state = pending.commit(range(len(chunk)))
            if head:
                # The head pairs each row's streams with the token after it.
                before = pending.streams[:-1]
                if streams is not None:
                    before = mx.concatenate([streams, before])
                paired = chunk if streams is not None else chunk[1:]
                if paired:
                    self.drafting = head.forward(self.drafting, before, paired).commit(
                        range(len(paired))
                    )
            streams, logits = pending.streams[-1:], pending.logits[-1:]
            # Dropped before the next forward: see Pending.
            del pending
            self._settle(logits, streams)
            if end == cut:
                mark = (
                    self.ids[:opening],
                    self.state.copy(),
                    self.drafting.copy() if head else None,
                    streams,
                )
                self.openings = [mark, *self.openings][:OPENINGS]
        self.streams = streams
        self.base = self.latest = (self.ids, self.state, self.drafting, streams)
        self.token = int(pick(logits, temperature)[0])

    def _settle(self, *arrays):
        states = self.state.layers + (self.drafting.layers if self.head else [])
        mx.eval(*arrays, *[v for s in states for v in s.values()])

    def tokens(self, limit, temperature=0.0):
        """Up to `limit` tokens, as they are settled. At a temperature above
        zero each position gets a draw, and a draft is kept where it equals the
        draw: a draft is one token, so it is accepted with its probability and
        otherwise the draw (which is not it) stands in, as in sampling one
        token at a time."""
        model, head = self.model, self.head
        sent = 0
        while sent < limit:
            count = min(self.drafts, limit - sent - 1)
            drafted = (
                head.draft(self.drafting, self.streams, self.token, count)
                if count > 0
                else []
            )
            block = [self.token, *drafted]
            # The round's first token is settled already: sent before the
            # forward that reads it, which settles the drafts after it.
            yield self.token
            pending = model.forward(self.state, block)
            picks = pick(pending.logits, temperature).tolist()
            kept = 0
            while kept < len(drafted) and drafted[kept] == picks[kept]:
                kept += 1
            self.rounds, self.drafted, self.kept = (
                self.rounds + 1,
                self.drafted + len(drafted),
                self.kept + kept,
            )
            path = range(kept + 1)
            self.ids = self.ids + block[: kept + 1]
            self.state = pending.commit(path)
            if head:
                before = mx.concatenate([self.streams, pending.streams[:kept]])
                self.drafting = head.forward(
                    self.drafting, before, block[: kept + 1]
                ).commit(path)
            # Left lazy: the next round's reads evaluate it with its own work.
            self.streams = pending.streams[kept : kept + 1]
            del pending  # Before the next forward: see Pending.
            self.latest = (self.ids, self.state, self.drafting, self.streams)
            self.token = picks[kept]
            yield from block[1 : kept + 1]
            sent += kept + 1
