"""Greedy decoding that verifies drafted tokens a block at a time.

A round drafts a few tokens with the checkpoint's draft head, or a block of
them with a DFlash draft model, runs the model once over the pending token
and the drafts, keeps the drafts the model agrees with, and takes the model's
own pick after them. With both drafts at hand a round uses the one that has
lately yielded more tokens a second: the draft model on code, lists and tool
calls, where most of its block holds, and the head on prose, where neither
gets far and the head costs a third as much. The tokens are those of
decoding one at a time, up to rounding: a product of several rows sums in a
different order than one of a single row, and where two experts are tied at
the router's cutoff the other one can get picked, which moves the state by a
few percent. That happens about once in 60,000 routings, so a verified and a
plain decode can part ways after a thousand tokens or so (they did not in the
first 128 of the runs here).
"""

import time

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
    # A drafted row is verified while its draft is this sure that it and the
    # drafts before it all hold: a row costs a sixth of a round, and one more
    # token is worth a round's time over the tokens it yields.
    SURE = 0.5
    # The draft head, which drafts a token a step, goes on to another while
    # it is this sure of those it has: on prose it stops at one and costs
    # what one draft always did, on tool calls it goes to three.
    MORE = 0.9
    LATELY = 0.9  # What a draft's tokens and seconds keep of the rounds before.
    # Rounds between turns of the draft that is behind, and the rounds of a
    # turn: a round's yield swings with the text, and two rounds are too few
    # to tell one draft from the other (the one behind then wins a turn by
    # luck and holds rounds it loses).
    TRY, RARELY, TURN = 16, 128, 4

    def __init__(self, model, head=None, drafts=3, flash=None):
        """`head` is the checkpoint's draft head, verified `drafts` tokens a
        round; `flash` a DFlash draft model."""
        self.model, self.head, self.flash = model, head, flash
        self.drafts = drafts if head else 0
        self.rounds = self.drafted = self.kept = 0
        self.ids = []  # The tokens the state has read, in order.
        # Resumable states: (tokens read, state, the drafts' states, streams).
        self.latest = self.base = ([], None, None, None)
        self.openings = []  # States after openings, the last used first.
        self.others = []  # The marks of the conversations before this one.
        self.reused = 0  # Of the last prompt, how many tokens were not read again.
        # Each draft's tokens, seconds and rounds lately, the rounds since
        # the one behind had its two, and how many it waits for the next.
        self.lately, self.ahead, self.wait = {}, 0, self.TRY

    def start(self, prompt, temperature=0.0, opening=0):
        """Read the prompt; the first generated token is then pending. A
        prompt that continues what this decoder has read (the next turn of a
        conversation) reads only what is new. `opening` is how many of its
        first tokens other conversations will start with too (the system
        prompt and tools): the state after them is kept for those."""
        model, head, flash = self.model, self.head, self.flash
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
                    state = state.copy()
                    drafting = tuple(d and d.copy() for d in drafting)
                    rest = [kept for kept in self.openings if kept is not mark]
                    self.openings = [mark, *rest]
                self.ids, self.state, self.drafting = ids, state, drafting
                self.reused, prompt = len(ids), prompt[len(ids) :]
                break
        else:
            mark = None
            self.state = model.state()
            self.drafting = (head and head.state(), flash and flash.state())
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
            taps = flash.layer_ids if flash else ()
            pending = model.forward(self.state, chunk, last=True, taps=taps)
            self.state = pending.commit(range(len(chunk)))
            heading, window = self.drafting
            if flash:
                window = flash.read(window, pending.taps)
            if head:
                # The head pairs each row's streams with the token after it.
                before = pending.streams[:-1]
                if streams is not None:
                    before = mx.concatenate([streams, before])
                paired = chunk if streams is not None else chunk[1:]
                if paired:
                    heading = head.forward(heading, before, paired).commit(
                        range(len(paired))
                    )
            self.drafting = (heading, window)
            streams, logits = pending.streams[-1:], pending.logits[-1:]
            # Dropped before the next forward: see Pending.
            del pending
            self._settle(logits, streams)
            if end == cut:
                mark = (
                    self.ids[:opening],
                    self.state.copy(),
                    tuple(d and d.copy() for d in self.drafting),
                    streams,
                )
                self.openings = [mark, *self.openings][:OPENINGS]
        self.streams = streams
        self.base = self.latest = (self.ids, self.state, self.drafting, streams)
        self.token = int(pick(logits, temperature)[0])

    def _settle(self, *arrays):
        heading, window = self.drafting
        states = [v for s in self.state.layers for v in s.values()]
        if heading:
            states += [v for s in heading.layers for v in s.values()]
        if window:
            states += [z for pair in self.flash.keys(window) for z in pair]
        mx.eval(*arrays, *states)

    def _draft(self):
        """The draft this round uses: "flash", "head" or None. Each has two
        rounds first; then the one ahead in tokens a second, but for TURN
        rounds of the other every so often, since the text changes under
        them: every TRY rounds, and half as often each time the other comes
        back well behind."""
        both = [name for name in ("flash", "head") if getattr(self, name)]
        if len(both) < 2:
            return both[0] if both else None
        for name in both:
            if self.lately.get(name, (0, 0, 0))[2] < 2:
                return name
        rate = {name: self.lately[name][0] / self.lately[name][1] for name in both}
        first, other = sorted(both, key=lambda name: -rate[name])
        self.ahead += 1
        if self.ahead <= self.wait:
            return first
        if self.ahead == self.wait + self.TURN:
            self.ahead = 0
            behind = rate[other] < 0.8 * rate[first]
            self.wait = min(2 * self.wait, self.RARELY) if behind else self.TRY
        return other

    def _yielded(self, name, tokens, seconds):
        had, took, rounds = self.lately.get(name, (0, 0, 0))
        self.lately[name] = (
            self.LATELY * had + tokens,
            self.LATELY * took + seconds,
            rounds + 1,
        )

    def _keep(self, before, pending, block, count):
        """Commit the first `count` rows of a round's forward from the marks
        `before` it."""
        ids, state, (heading, window), streams = before
        path = range(count)
        self.ids = ids + block[:count]
        self.state = pending.commit(path)
        # Both drafts follow every round, whichever drafted it. Neither is
        # computed until its draft reads it: the one not in use costs
        # nothing until its next rounds, which catch up in one pass.
        if self.flash:
            window = self.flash.read(window, pending.taps, count)
        if self.head:
            rows = mx.concatenate([streams, pending.streams[: count - 1]])
            heading = self.head.forward(heading, rows, block[:count]).commit(path)
        self.drafting = (heading, window)
        self.streams = pending.streams[count - 1 : count]
        self.latest = (self.ids, self.state, self.drafting, self.streams)

    def tokens(self, limit, temperature=0.0):
        """Up to `limit` tokens, as they are settled. At a temperature above
        zero each position gets a draw, and a draft is kept where it equals the
        draw: a draft is one token, so it is accepted with its probability and
        otherwise the draw (which is not it) stands in, as in sampling one
        token at a time."""
        model, head, flash = self.model, self.head, self.flash
        sent = 0
        while sent < limit:
            began = time.perf_counter()
            room = limit - sent - 1
            heading, window = self.drafting
            name = self._draft() if room > 0 else None
            if name == "flash":
                most = min(flash.block - 1, room)
                drafted, sure = flash.draft(window, self.token, most)
                # The rows worth verifying: see SURE.
                held, keep = 1.0, 0
                while keep < len(drafted) and held * sure[keep] >= self.SURE:
                    held *= sure[keep]
                    keep += 1
                drafted = drafted[:keep]
            elif name == "head":
                count = min(self.drafts, room)
                drafted = head.draft(
                    heading, self.streams, self.token, count, self.SURE, self.MORE
                )
            else:
                drafted = []
            block = [self.token, *drafted]
            # The round's first token is settled already: sent before the
            # forward that reads it, which settles the drafts after it. The
            # time the client takes over it is not the draft's.
            spent = time.perf_counter() - began
            yield self.token
            began = time.perf_counter()
            pending = model.forward(
                self.state, block, taps=flash.layer_ids if flash else ()
            )
            picks = pick(pending.logits, temperature).tolist()
            kept = 0
            while kept < len(drafted) and drafted[kept] == picks[kept]:
                kept += 1
            self.rounds, self.drafted, self.kept = (
                self.rounds + 1,
                self.drafted + len(drafted),
                self.kept + kept,
            )
            before = (self.ids, self.state, self.drafting, self.streams)
            self._keep(before, pending, block, kept + 1)
            self.token = picks[kept]
            if name:
                self._yielded(name, kept + 1, spent + time.perf_counter() - began)
            taken = 1
            try:
                for token in block[1 : kept + 1]:
                    taken += 1
                    yield token
            except GeneratorExit:
                # The client stopped inside the round (the answer ended):
                # the state keeps the tokens it took and no more, so that
                # its next prompt, which has just those, continues it.
                self._keep(before, pending, block, taken)
                raise
            finally:
                del pending  # Before the next forward: see Pending.
            sent += kept + 1
