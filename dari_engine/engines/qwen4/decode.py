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

from .dflash import LookupIndex, Window
from .model import CHUNK, ROOMY
from .weights import matrix_accelerator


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
    LATELY = 0.8  # What a draft's tokens and seconds keep of the rounds before.
    # A 3-draft head tops out near 2.5 tokens/round; while DFlash averages at
    # least this many tokens/round, probing the head only loses time.
    FLASH_ENOUGH = 2.5
    # Verification tree width and measured round cost (ms, R=1..16) for DFlash2
    # selector trees: explicitly encodes the R=8 -> R=9 8x8-tile step cliff so
    # trees stay within <=8 rows unless a wider subtree strictly pays for it.
    TREE_ROWS = 16
    LOOKUP = True
    ROUND_COST = (
        (
            17.3, 20.7, 22.1, 23.5, 24.2, 24.9, 26.3, 27.6,
            30.6, 31.4, 32.3, 33.1, 34.1, 35.1, 36.0, 37.0,
        )
        if matrix_accelerator()
        else (
            20.8, 24.4, 27.9, 31.5, 30.7, 31.9, 32.9, 33.7,
            44.1, 45.6, 47.0, 48.4, 49.7, 51.1, 52.4, 53.7,
        )
    )
    # Rounds between turns of the draft that is behind, and the rounds of a
    # turn when DFlash is below FLASH_ENOUGH.
    TRY, RARELY, TURN = 16, 128, 2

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
        # Each draft's tokens, seconds, rounds and EWMA weight lately, the
        # rounds since the one behind had its turn, and how many it waits.
        self.lately, self.ahead, self.wait = {}, 0, self.TRY
        self._last_draft = None
        self._lookup = LookupIndex() if flash else None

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
        if self._lookup is not None and (
            mark is not self.latest or len(self._lookup.tokens) > len(self.ids)
        ):
            self._lookup = LookupIndex()
        cut = opening - len(self.ids)  # Where the opening ends in what is left.
        if opening < OPENING or not 0 < cut < len(prompt):
            cut = 0
        self.ids = self.ids + list(prompt)
        model.expect(self.state, prompt)
        starts = [*range(0, cut, CHUNK), *range(cut, len(prompt), CHUNK)]
        flash_win = getattr(flash, "window", len(prompt)) if flash else 0
        for i, end in zip(starts, [*starts[1:], len(prompt)]):
            chunk = prompt[i:end]
            need_flash = bool(
                flash
                and (
                    end > len(prompt) - flash_win
                    or (cut and i < cut and end > cut - flash_win)
                )
            )
            taps = flash.layer_ids if need_flash else ()
            want_logits = end == len(prompt)
            pending = model.forward(
                self.state, chunk, last=True, taps=taps, logits=want_logits
            )
            self.state = pending.commit(range(len(chunk)))
            heading, window = self.drafting
            if flash:
                if need_flash:
                    window = flash.read(window, pending.taps)
                else:
                    window = Window(
                        window.layers,
                        window.pos + len(chunk),
                        window.tail,
                        window.cursor,
                        window.valid,
                    )
            if head:
                # The head pairs each row's streams with the token after it.
                before = pending.streams[:-1]
                if streams is not None:
                    before = mx.concatenate([streams, before])
                paired = chunk if streams is not None else chunk[1:]
                heading = self._flush_head(heading, before if paired else None, paired)
            self.drafting = (heading, window)
            streams = pending.streams[-1:]
            logits = pending.logits[-1:] if want_logits else None
            # Dropped before the next forward: see Pending.
            del pending
            settle = (logits, streams) if want_logits else (streams,)
            self._settle(*settle, flush_flash=(end == cut or want_logits))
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
        self.wait = self.TRY
        self.ahead = min(self.ahead, self.TRY)
        if len(self.lately) >= 2:
            for name, (had, took, rounds, weight) in list(self.lately.items()):
                if weight > 1.0:
                    scale = 1.0 / weight
                    self.lately[name] = (had * scale, took * scale, rounds, 1.0)
        self.token = int(pick(logits, temperature)[0])

    def _settle(self, *arrays, flush_flash=True):
        heading, window = self.drafting
        states = [v for s in self.state.layers for v in s.values()]
        if heading:
            states += [v for s in heading.layers for v in s.values()]
        if window:
            if flush_flash:
                states += [z for pair in self.flash.keys(window) for z in pair]
            elif window.tail:
                states += list(window.tail)
        mx.eval(*arrays, *states)

    def _draft(self):
        """The draft this round uses: "flash", "head" or None. Starts on
        DFlash and keeps it while it averages at least FLASH_ENOUGH tokens per
        round (beyond what a 3-draft head can beat). When DFlash drops below
        that (e.g. an out-of-distribution tool turn), probes the head and runs
        whichever yields more tokens a second, with periodic TURN-round probes
        of the other."""
        both = [name for name in ("flash", "head") if getattr(self, name)]
        if len(both) < 2:
            return both[0] if both else None
        flash_had, _, flash_rounds, flash_w = self.lately.get(
            "flash", (0.0, 0.0, 0, 0.0)
        )
        if flash_rounds < 2:
            return "flash"
        if flash_had / flash_w >= self.FLASH_ENOUGH:
            self.ahead = 0
            return "flash"
        if self.lately.get("head", (0.0, 0.0, 0, 0.0))[2] < 2:
            return "head"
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
        had, took, rounds, weight = self.lately.get(name, (0.0, 0.0, 0, 0.0))
        self.lately[name] = (
            self.LATELY * had + tokens,
            self.LATELY * took + seconds,
            rounds + 1,
            self.LATELY * weight + 1.0,
        )

    def _queue_head(self, heading, rows, kept):
        """Defer the head's KV update across rounds so DFlash rounds build zero
        head graphs and catch-up runs in one batched KV-only Head.read()."""
        if not hasattr(self.head, "read"):
            return self.head.forward(heading, rows, kept).commit(range(len(kept)))
        queued = heading.__class__.__new__(heading.__class__)
        queued.pos, queued.half_pos, queued.ids = heading.pos, heading.half_pos, heading.ids
        queued.layers = heading.layers
        queued.pending_read = (*getattr(heading, "pending_read", ()), (rows, kept))
        return queued

    def _flush_head(self, heading, extra_rows=None, extra_tokens=()):
        """Apply any queued decode KV updates (plus optional prefill rows) in
        one batched KV-only Head.read() call."""
        queued = getattr(heading, "pending_read", ()) if heading else ()
        if not queued and not extra_tokens:
            return heading
        rows_list = [r for r, _ in queued]
        toks = [t for _, ks in queued for t in ks]
        if extra_tokens:
            rows_list.append(extra_rows)
            toks.extend(extra_tokens)
        rows = rows_list[0] if len(rows_list) == 1 else mx.concatenate(rows_list)
        if hasattr(self.head, "read"):
            return self.head.read(heading, rows, toks)
        return self.head.forward(heading, rows, toks, last=True).commit(range(len(toks)))

    def _keep(self, before, pending, block, path):
        """Commit the rows along `path` of a round's forward from the marks
        `before` it."""
        ids, state, (heading, window), streams = before
        if isinstance(path, int):
            path = list(range(path))
        else:
            path = list(path)
        kept = [block[i] for i in path]
        is_prefix = path == list(range(len(path)))
        self.ids = ids + kept
        self.state = pending.commit(path)
        # Both drafts follow every round, whichever drafted it. Neither is
        # computed until its draft reads it: the one not in use costs
        # nothing until its next rounds, which catch up in one pass.
        if self.flash:
            taps = pending.taps
            if is_prefix:
                window = self.flash.read(window, taps, len(path))
            else:
                at = mx.array(path)
                window = self.flash.read(
                    window, {L: taps[L][at] for L in self.flash.layer_ids}
                )
        if self.head:
            if len(path) == 1:
                rows = streams
            elif is_prefix:
                rows = mx.concatenate([streams, pending.streams[: len(path) - 1]])
            else:
                rows = mx.concatenate([streams, pending.streams[mx.array(path[:-1])]])
            heading = self._queue_head(heading, rows, kept)
        self.drafting = (heading, window)
        last = path[-1]
        self.streams = pending.streams[last : last + 1]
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
            room = limit - sent - 1
            heading, window = self.drafting
            name = self._draft() if room > 0 else None
            # Exclude deferred catch-up work from the other drafter's rounds so
            # switching never distorts a drafter's measured tok/s.
            if name == "flash" and len(getattr(window, "tail", ())) > 1:
                mx.eval(*[z for pair in flash.keys(window) for z in pair])
            elif name == "head" and heading and self._last_draft == "flash":
                heading = self._flush_head(heading)
                self.drafting = (heading, window)
                mx.eval(*[v for s in heading.layers for v in s.values()])
            self._last_draft = name
            began = time.perf_counter()
            parents = None
            if name == "flash":
                most = min(flash.block - 1, room)
                if hasattr(flash, "tree"):
                    chain, match_len = (), 0
                    if self.LOOKUP and self._lookup is not None:
                        idx = self._lookup
                        if len(idx.tokens) < len(self.ids):
                            idx.append(self.ids[len(idx.tokens) :])
                        idx.append((self.token,))
                        if idx.match_len:
                            chain = idx.proposals(min(self.TREE_ROWS - 1, room))
                            match_len = idx.match_len
                    recent = (*self.ids[-63:], self.token)
                    block, parents = flash.tree(
                        window,
                        self.token,
                        min(self.TREE_ROWS, room + 1),
                        None if self.SURE == 0.0 else self.ROUND_COST,
                        most,
                        chain=chain,
                        match_len=match_len,
                        recent=recent,
                    )
                    drafted = block[1:]
                else:
                    drafted, sure = flash.draft(window, self.token, most)
                    held, keep = 1.0, 0
                    while keep < len(drafted) and held * sure[keep] >= self.SURE:
                        held *= sure[keep]
                        keep += 1
                    drafted = drafted[:keep]
                    block = [self.token, *drafted]
            elif name == "head":
                if getattr(heading, "pending_read", ()):
                    heading = self._flush_head(heading)
                    self.drafting = (heading, window)
                count = min(self.drafts, room)
                drafted = head.draft(
                    heading, self.streams, self.token, count, self.SURE, self.MORE
                )
                block = [self.token, *drafted]
            else:
                drafted = []
                block = [self.token]
            # The round's first token is settled already: sent before the
            # forward that reads it, which settles the drafts after it. The
            # time the client takes over it is not the draft's.
            spent = time.perf_counter() - began
            yield self.token
            began = time.perf_counter()
            pending = model.forward(
                self.state, block, parents, taps=flash.layer_ids if flash else ()
            )
            picks = pick(pending.logits, temperature).tolist()
            if parents is None:
                kept = 0
                while kept < len(drafted) and drafted[kept] == picks[kept]:
                    kept += 1
                path = list(range(kept + 1))
            else:
                children = [[] for _ in range(len(block))]
                for i in range(1, len(block)):
                    children[parents[i]].append(i)
                path = [0]
                while True:
                    want = picks[path[-1]]
                    nxt = next((ch for ch in children[path[-1]] if block[ch] == want), None)
                    if nxt is None:
                        break
                    path.append(nxt)
                kept = len(path) - 1
            if parents is not None and hasattr(flash, "observe_tree"):
                flash.observe_tree(path, picks)
            self.rounds, self.drafted, self.kept = (
                self.rounds + 1,
                self.drafted + len(drafted),
                self.kept + kept,
            )
            before = (self.ids, self.state, self.drafting, self.streams)
            self._keep(before, pending, block, path)
            self.token = picks[path[-1]]
            if name:
                self._yielded(name, kept + 1, spent + time.perf_counter() - began)
            taken = 1
            try:
                for i in path[1:]:
                    taken += 1
                    yield block[i]
            except GeneratorExit:
                # The client stopped inside the round (the answer ended):
                # the state keeps the tokens it took and no more, so that
                # its next prompt, which has just those, continues it.
                self._keep(before, pending, block, path[:taken])
                raise
            finally:
                del pending  # Before the next forward: see Pending.
            sent += kept + 1
