"""Qwen4 text model: forward over rows of new tokens, with state that commits
any path through them.

A forward takes the committed state and R new tokens and returns logits for
every row. Each row continues the state or an earlier row, so the rows are a
chain or a tree of candidate continuations. Nothing is written until
`commit(path)`, which advances the state along one path from the root:
speculative rows that were rejected cost no rewind.

Layout: 4 residual streams (hyper-connections) of `hidden` each. Each layer is
a mixer (Gated DeltaNet, or sparse attention every fourth layer) and an MoE,
both read from a learned mix of the streams and injected back into all four.
One layer first adds a hashed n-gram embedding (PLE) looked up from token ids.
"""

import math
import os

# On M5 GPUs MLX runs float32 products of two or more rows as TF32 (error
# 1e-3, against 1e-7 for one row), so a verified row would not score what the
# same token decoded alone scores, and speculative decoding would change the
# text. Read when MLX first multiplies, so it holds if set before that.
os.environ.setdefault("MLX_ENABLE_TF32", "0")

import mlx.core as mx
import numpy as np

from . import experts, streams, weights
from . import weights as weights_module
from .delta import MAX_ROWS
from .delta import chain as delta_chain
from .delta import few as delta_few
from .delta import rows as delta_rows
from .weights import Packed, join, lin, narrow, tiled, widen
from .weights import rows as embedding

# A Mac with memory to spare beyond the weights (about 21 GiB) and the system.
ROOMY = mx.device_info()["memory_size"] >= 44 << 30
# Rows per prompt forward: weights are read once for all, and the more routes
# an expert gets the fuller its tiles of eight (512 rows read 6-8% faster than
# 256, for about 1 GiB; on a 36 GB Mac that gigabyte goes to swap and a prompt
# reads several times slower). On M5 chips the experts' products run on the
# matrix units, which want more rows still (an M5 Pro's experts run 11
# TFLOPS at 32 routes an expert and 15 at 64: a 4K-token prompt reads at
# 2,005 tok/s in 1,024-row chunks and 2,123 in 2,048); an M4 Pro reads
# 1,024-row chunks a quarter slower.
CHUNK = (2048 if weights.matrix_accelerator() else 512) if ROOMY else 256


_scores = mx.fast.metal_kernel(
    name="qwen4_attend_scores",
    input_names=["q", "k", "index"],
    output_names=["scores"],
    source=experts.shader("attend_scores.metal"),
)

_values = mx.fast.metal_kernel(
    name="qwen4_attend_values",
    input_names=["weight", "v", "index"],
    output_names=["out"],
    source=experts.shader("attend_values.metal"),
)

_pick = mx.fast.metal_kernel(
    name="qwen4_attend_pick",
    input_names=["dims", "scores", "fresh", "near", "spans"],
    output_names=["index"],
    source=experts.shader("attend_pick.metal"),
)

_chosen = mx.fast.metal_kernel(
    name="qwen4_attend_chosen",
    input_names=["dims", "rank"],
    output_names=["chosen"],
    source=experts.shader("attend_chosen.metal"),
)


@mx.compile
def rms(x, weight, group=None, eps=1e-6):
    shape = x.shape
    if group:
        x = x.reshape(*shape[:-1], -1, group)
    x = x * mx.rsqrt(mx.mean(x * x, axis=-1, keepdims=True) + eps)
    return x.reshape(shape) * (1.0 + weight)


@mx.compile
def silu(x):
    return x * mx.sigmoid(x)


@mx.compile
def write(h, x, inject):
    """The streams after a layer wrote x into each by its own amount."""
    return h + (x[:, None, :] * inject[:, :, None]).reshape(h.shape)


@mx.compile
def squashed(x):
    return silu(x / 4)


@mx.compile
def blend(gate, n, hidden):
    """The mean over the streams of the gated normalized streams."""
    return mx.mean((gate * n).reshape(-1, 4, hidden), axis=1)


@mx.compile
def injection(z):
    return 2 * mx.sigmoid(z / 4)


@mx.compile
def decay(a, dt, rate):
    """DeltaNet's log decay per row and head."""
    return rate * mx.logaddexp(a + dt, 0)


@mx.compile
def gated(gu, inter):
    return silu(gu[:, :inter]) * gu[:, inter:]


@mx.compile
def with_shared(out, gate, shared):
    return out + mx.sigmoid(gate) * shared


@mx.compile
def rotate(x, cos, sin):
    """RoPE on the leading `cos.shape[-1]` dims of x; cos/sin broadcast."""
    n = cos.shape[-1]
    a, rest = x[..., :n], x[..., n:]
    half = mx.concatenate([-a[..., n // 2 :], a[..., : n // 2]], axis=-1)
    return mx.concatenate([a * cos + half * sin, rest], axis=-1)


class Rows:
    """How the rows of one forward hang together: `parents[i]` is the earlier
    row that row i continues, or -1 for the committed state."""

    def __init__(self, parents):
        self.parents = np.asarray(parents, dtype=np.int64)
        count = len(self.parents)
        self.depth = np.zeros(count, dtype=np.int64)
        self.within = np.eye(count, dtype=bool)  # [i, j]: j is i or above it
        self.all = None  # `seen`, computed once for the layers of a forward.
        for i, p in enumerate(self.parents):
            if p >= 0:
                self.depth[i] = self.depth[p] + 1
                self.within[i] |= self.within[p]

    def seen(self, before):
        """For each row the tokens it sees when it sees everything: the
        `before` committed ones and its own ancestors among the rows."""
        if self.all is None or self.all[0] != before:
            count = len(self.parents)
            index = np.tile(np.arange(before + count, dtype=np.uint32), (count, 1))
            index[:, before:][~self.within] = NONE
            self.all = (before, mx.array(index))
        return self.all[1]

    def back(self, distance, keep):
        """Where each row's ancestor `distance` back sits in a history of
        `keep` state rows followed by these rows."""
        at = np.arange(len(self.parents))
        for _ in range(distance):
            at = np.where(at >= 0, self.parents[np.maximum(at, 0)], at - 1)
        return at + keep

    @staticmethod
    def tail(path, keep, count):
        """The last `count` entries of that history once `path` is committed."""
        return ([*range(keep), *(keep + i for i in path)])[-count:] if count else []


def take(t, at):
    """Rows of t at integer positions (possibly none)."""
    return t[mx.array(np.asarray(at, dtype=np.int32))]


STEP = 4096  # Storage grows by this many rows: few distinct buffer sizes.
# The mix kernels read their two matrices (4 MB, 81 times a forward) once
# for all rows, but give each output one simdgroup: from seven rows to
# sixteen the eight-row tiles spread the work wider, and past that MLX's
# product wins.
MIX_TILED = (7, 16)
# On M5 GPUs the experts of rows read in half precision go sorted through
# MLX's product, but for these row counts, where the tiles are faster.
GROUPED = weights.FAST and weights.matrix_accelerator()
TILED_BETWEEN = range(40, 96)
HALF = {'f16': mx.float16, 'bf16': mx.bfloat16}.get(os.environ.get('QWEN4_ATTEND', 'f16'), mx.float32)
CHOOSERS = 256  # Threads choosing a row's blocks.
ATTEND_ROWS = 16  # Up to this many rows attend in one kernel, over named tokens.
ATTEND_BLOCK = 1024  # Rows of a chunk attending at once.
SHARE = 8  # Tokens a simdgroup scores.
SHARED_ROWS = 4  # From this many rows a simdgroup attends for heads sharing keys.
WIDE = 8  # Value dimensions a simdgroup sums.
NONE = 0xFFFFFFFF  # No token: a slot of a row's list it does not use.
AHEAD = 1  # Layers set up before the GPU is given them.
ROUTE_ROWS = 16  # Up to this many rows are routed in kernels of their own.
# Half-precision tiles are 9% faster on an M4 GPU and no faster on an M5's.
HALF_TILES = not weights.matrix_accelerator()
TILED_ROWS = 17  # From this many rows the experts run in tiles of eight routes.
ENDS = 8  # Up to this many rows, a forward keeps the DeltaNet state after each.


def dense(w):
    """A float copy of a matrix that may be packed."""
    if not isinstance(w, Packed):
        return w
    return mx.dequantize(w.weight, w.scales, w.biases, w.group, w.bits).astype(
        mx.float32
    )


def written(storage, rows, at, axis):
    """`storage` with `rows` written from index `at` along `axis`, grown if
    they run past its end. Rows past a state's own are free to overwrite."""
    need = at + rows.shape[axis]
    if need > storage.shape[axis]:
        shape = list(storage.shape)
        shape[axis] = -(-need // STEP) * STEP - shape[axis]
        storage = mx.concatenate([storage, mx.zeros(shape, storage.dtype)], axis)
    return mx.slice_update(storage, rows, mx.array([at]), (axis,))


def along(storage, at, path, axis):
    """Storage whose rows from `at` are the written rows at `path`, in order
    (a chain from the first row leaves them where they are)."""
    if list(path) == list(range(len(path))):
        return storage
    picked = mx.take(storage, mx.array([at + i for i in path]), axis=axis)
    return mx.slice_update(storage, picked, mx.array([at]), (axis,))


def conv_rows(history, weight, rows, keep, dilation=1):
    """Causal depthwise conv + SiLU over each row's own ancestors. `history`
    is `keep` rows of state followed by the rows."""
    taps = weight.shape[-1]
    out = 0
    for j in range(taps):
        at = rows.back((taps - 1 - j) * dilation, keep)
        out = out + take(history, at) * weight[:, j]
    return silu(out)


def is_prime(n):
    if n < 2 or n % 2 == 0:
        return n == 2
    return all(n % d for d in range(3, math.isqrt(n) + 1, 2))


def head_sizes(base, heads):
    """Each n-gram head hashes into a table whose size is the next prime."""
    sizes, prime = [], base - 1
    for _ in range(heads):
        prime += 1
        while not is_prime(prime):
            prime += 1
        sizes.append(prime)
    return sizes


class State:
    """Everything a continuation needs. A forward writes its rows into the
    attention storage past the state's own rows, which the state never reads,
    so a state stays valid until a forward from a state before it writes over
    its rows."""

    def __init__(self, model, layers):
        c = model.config
        self.pos = 0
        eos = model.eos
        self.ids = [eos, eos]  # n-gram context
        self.layers = []
        for layer in layers:
            s = {}
            if "ple" in layer:
                s["ple_conv"] = mx.zeros((layer["ple_state"], 4 * model.hidden))
            if layer["kind"] == "delta":
                s["conv"] = mx.zeros(
                    (c["linear_conv_kernel_dim"] - 1, layer["conv"].shape[0])
                )
                s["S"] = mx.zeros(
                    (
                        c["linear_num_value_heads"],
                        c["linear_key_head_dim"],
                        c["linear_value_head_dim"],
                    )
                )
            else:
                # Storage: the first `pos` rows (blocks for `groups`) are the
                # state's; the rest are scratch. The states that continue one
                # another share it, so that one array is ever held and a
                # forward writes its rows in place.
                empty = mx.zeros((1, c["num_key_value_heads"], 0, c["head_dim"]))
                s["store"] = {
                    "k": empty,
                    "v": empty,
                    "groups": mx.zeros((0, c["indexer_head_dim"])),  # compressed keys
                }
                s["tail"] = mx.zeros((0, c["indexer_head_dim"]))  # open block's keys
            self.layers.append(s)


    def copy(self):
        """This state with storage of its own (the same arrays until either
        writes): for a continuation that parts ways with this one."""
        new = State.__new__(State)
        new.pos, new.ids = self.pos, self.ids
        new.layers = [
            {k: dict(v) if k == "store" else v for k, v in s.items()}
            for s in self.layers
        ]
        return new


class Pending:
    """Rows computed but not committed. `streams` is each row's residual
    streams before the last mix: what the draft head reads. It holds the
    attention storage its rows were written to: let go of it before the next
    forward, or that forward copies the storage to write its own rows."""

    def __init__(self, state, tokens, logits, streams, parts, taps=None):
        self.state, self.tokens, self.parts = state, tokens, parts
        self.logits, self.streams = logits, streams
        self.taps = taps  # Layer -> the streams after it, when asked for.

    def commit(self, path):
        """The state after the rows in `path`, a chain from the root."""
        path = list(path)
        old, new = self.state, State.__new__(State)
        new.pos = old.pos + len(path)
        new.ids = (old.ids + [self.tokens[i] for i in path])[-2:]
        new.layers = [part(path) for part in self.parts]
        return new


class Model:
    def __init__(self, config, weights):
        c = self.config = config
        self.hidden = c["hidden_size"]
        eos = c["eos_token_id"]
        self.eos = eos[0] if isinstance(eos, list) else eos
        w = weights.__getitem__
        self.embed = w("embed_tokens.weight")
        self.head = weights["lm_head.weight"]
        # A second copy of the output matrix for two rows or more: the kernels
        # that read a matrix once for several rows take 4- or 8-bit fields.
        self.head_rows = self.head
        if isinstance(self.head, Packed) and self.head.bits not in (4, 8):
            self.head_rows = widen(self.head)
        self.mixer = self._residual(w, "hyper_connection_mixer.")
        self._drafting_head = None
        dim = int(
            c["head_dim"] * c["rope_parameters"].get("partial_rotary_factor", 1.0)
        )
        self.inv_freq = 1.0 / (
            c["rope_parameters"]["rope_theta"] ** (np.arange(0, dim, 2) / dim)
        )
        ple = c.get("ple_layer_ids", [])
        self.layers = [
            self._layer(weights, f"layers.{i}.", kind, i + 1 in ple)
            for i, kind in enumerate(c["layer_types"])
        ]
        if weights_module.INT8:
            from . import int8

            int8.prepare([self.layers, self.mixer])

    def _layer(self, weights, p, kind, ple):
        c = self.config
        w = weights.__getitem__
        layer = {
            "kind": "delta" if kind == "linear_attention" else "attention",
            "attn_hc": self._residual(w, p + "attn_hyper_connection."),
            "mlp_hc": self._residual(w, p + "mlp_hyper_connection."),
            # The router and the shared expert's gate read x in one product,
            # as do the shared expert's gate and up matrices.
            "scores": join(
                [
                    w(p + "mlp.gate.weight"),
                    dense(w(p + "mlp.shared_expert_gate.weight")),
                ]
            ),
            "gate": w(p + "mlp.experts.gate"),
            "up": w(p + "mlp.experts.up"),
            "down": w(p + "mlp.experts.down"),
            "shared": join(
                [w(p + f"mlp.shared_expert.{n}_proj.weight") for n in ("gate", "up")]
            ),
            "shared_down": w(p + "mlp.shared_expert.down_proj.weight"),
        }
        if kind == "linear_attention":
            a = p + "linear_attn."
            layer.update(
                read=join(
                    [w(a + f"in_proj_{n}.weight") for n in ("qkv", "z", "b", "a")]
                ),
                conv=w(a + "conv1d.weight"),
                decay=-mx.exp(w(a + "A_log")),
                dt=w(a + "dt_bias"),
                norm=w(a + "norm.weight"),
                out=w(a + "out_proj.weight"),
            )
        else:
            a = p + "self_attn."
            layer.update(
                read=join(
                    [
                        w(a + "q_proj.weight"),
                        w(a + "k_proj.weight"),
                        w(a + "v_proj.weight"),
                        w(a + "indexer.index_qk_proj.weight"),
                    ]
                ),
                o=w(a + "o_proj.weight"),
                q_norm=w(a + "q_norm.weight"),
                k_norm=w(a + "k_norm.weight"),
                index_q=w(a + "indexer.q_layernorm.weight"),
                index_k=w(a + "indexer.k_layernorm.weight"),
            )
        if ple:
            e = p + "ple."
            heads = (c["ngram_size"] - 1) * c["heads_per_ngram"]
            sizes = head_sizes(c["ngram_vocab_size_base"], heads)
            layer["ple"] = {
                "multipliers": [
                    int(m)
                    for m in np.array(w(e + "ple_embedding.layer_multipliers")).tolist()
                ],
                "sizes": np.array(sizes, dtype=np.uint64),
                "offsets": np.concatenate([[0], np.cumsum(sizes)[:-1]]).astype(
                    np.uint64
                ),
                "table": w(e + "table"),
                "key": w(e + "key_proj.weight"),
                "value": w(e + "value_proj.weight"),
                "norm_key": w(e + "norm_key.weight"),
                "norm_query": w(e + "norm_query.weight"),
                "norm_conv": w(e + "norm_conv.weight"),
                "conv": w(e + "conv1d.weight"),
            }
            layer["ple_state"] = (c["ple_conv_kernel_size"] - 1) * c["ngram_size"]
        return layer

    @staticmethod
    def _residual(w, p):
        names = {
            "norm": "hc_norm",
            "down": "input_mix_weight_down",
            "up": "input_mix_weight_up",
        }
        r = {k: w(f"{p}{v}.weight") for k, v in names.items()}
        if "mixer" not in p:
            r["inject"] = w(p + "block_inject_weight.weight")
        return r

    def state(self):
        return State(self, self.layers)

    def prefill(self, state, tokens):
        """Commit every token; returns (state, logits of the last chunk)."""
        logits = None
        self.expect(state, tokens)
        for i in range(0, len(tokens), CHUNK):
            chunk = tokens[i : i + CHUNK]
            pending = self.forward(state, chunk, last=True)
            state, logits = pending.commit(range(len(pending.tokens))), pending.logits
            del pending  # Before the next forward: see Pending.
            mx.eval(logits, *[v for s in state.layers for v in s.values()])
        return state, logits

    def forward(self, state, tokens, parents=None, last=False, taps=()):
        """Logits for each token (for the last alone with `last`); `parents`
        makes the rows a tree (see Rows), and by default they are a chain.
        `taps` names layers whose output streams to keep (Pending.taps)."""
        rows = Rows(np.arange(len(tokens)) - 1 if parents is None else parents)
        h = mx.tile(embedding(self.embed, mx.array(tokens)), (1, 4))
        return self._run(self.layers, self.mixer, state, tokens, rows, h, last, taps)

    def drafting_head(self):
        """The output matrix the drafts are scored by, made at first use: the
        checkpoint's is half a gigabyte a read, and a draft is only a guess,
        so a 4-bit copy scores it in half the traffic."""
        if self._drafting_head is None:
            head = self.head
            packed = isinstance(head, Packed) and head.shape[1] % 128 == 0
            wide = packed and head.bits > 4
            self._drafting_head = narrow(head) if wide else self.head_rows
        return self._drafting_head

    def _run(self, layers, mixer, state, tokens, rows, h, last=False, taps=()):
        H, count, parts, kept = self.hidden, len(tokens), [], {}
        rope = self._rope(state.pos + rows.depth)
        mixers = [layer["attn_hc"] for layer in layers[1:]] + [mixer]
        n = None  # The streams normalized for the next read, where a write left them.
        for layer, s, after in zip(layers, state.layers, mixers):
            part = {}
            if "ple" in layer:
                h = h + self._ple(layer, s, state.ids, tokens, rows, h, part)
                n = None
            x, inject = self._mix(layer["attn_hc"], h, n)
            if layer["kind"] == "delta":
                x = self._delta(layer, s, x, rows, part)
            else:
                x = self._attention(layer, s, x, state.pos, rows, part, rope)
            h, n = self._write(h, x, inject, layer["mlp_hc"])
            x, inject = self._mix(layer["mlp_hc"], h, n)
            x = self._moe(layer, x)
            h, n = self._write(h, x, inject, after)
            if len(parts) in taps:
                kept[len(parts)] = h
            parts.append(lambda path, part=part: {k: f(path) for k, f in part.items()})
            if len(parts) % AHEAD == 0:
                # The GPU starts on these layers while the next are set up.
                mx.async_eval(h)
        x = self._mix(mixer, h, n)[0].astype(mx.float32)
        if last:
            x = x[-1:]
        head = self.head_rows if len(x) >= 2 else self.head
        return Pending(state, list(tokens), lin(x, head), h, parts, kept or None)

    def _write(self, h, x, inject, r):
        """The streams after a layer wrote x into them and, for a prompt
        chunk, the same normalized for the read `r` that follows."""
        H = self.hidden
        if h.shape[0] >= weights.WIDE and streams.fits_wide(r, H):
            return streams.written(h, x, inject, r, H)
        return write(h, x, inject), None

    def _mix(self, r, h, n=None):
        """Read one vector from the streams; how much to write back to each."""
        H = self.hidden
        if streams.fits(r) and h.shape[0] < MIX_TILED[0]:
            return streams.mix(r, h, H)
        if streams.fits(r) and h.shape[0] <= MIX_TILED[1]:
            # A verification block: both matrices read once for its rows.
            if "both" not in r:
                r["both"] = join([r["down"], r["inject"]])[0]
            low = r["down"].shape[0]
            n = rms(h, r["norm"], H)
            down = tiled(n, r["both"])
            gate = mx.sigmoid(tiled(squashed(down[:, :low]), r["up"]))
            return blend(gate, n, H), injection(down[:, low:])
        if h.shape[0] >= weights.WIDE and streams.fits_wide(r, H):
            mixed, rest = streams.wide(r, h, H, squashed, n)
            return mixed, injection(rest) if "inject" in r else None
        n = rms(h, r["norm"], H)
        gate = mx.sigmoid(lin(squashed(lin(n, r["down"])), r["up"]))
        mixed = blend(gate, n, H)
        inject = injection(lin(n, r["inject"])) if "inject" in r else None
        return mixed, inject

    def _ngrams(self, p, context, tokens, rows):
        """The table rows of each token: by its bigram and trigram, hashed."""
        history = np.array(list(context) + list(tokens), dtype=np.uint64)
        t0, t1, t2 = history[2:], history[rows.back(1, 2)], history[rows.back(2, 2)]
        t2[t1 == self.eos] = self.eos  # an n-gram never reaches across EOS
        m0, m1, m2 = (np.uint64(m) for m in p["multipliers"])
        bigram = (t0 * m0) ^ (t1 * m1)
        trigram = bigram ^ (t2 * m2)
        half = len(p["sizes"]) // 2
        return np.concatenate(
            [
                bigram[:, None] % p["sizes"][None, :half] + p["offsets"][None, :half],
                trigram[:, None] % p["sizes"][None, half:] + p["offsets"][None, half:],
            ],
            axis=1,
        )

    def expect(self, state, tokens):
        """Tell the system which table rows a prompt will read, so the disk
        fetches them while the first chunks compute."""
        for layer in self.layers:
            if "ple" in layer and hasattr(layer["ple"]["table"], "expect"):
                rows = Rows(np.arange(len(tokens)) - 1)
                ids = self._ngrams(layer["ple"], state.ids, tokens, rows)
                layer["ple"]["table"].expect(ids)

    def _ple(self, layer, s, context, tokens, rows, h, part):
        p, H = layer["ple"], self.hidden
        ids = self._ngrams(p, context, tokens, rows)
        e = p["table"].rows(ids).reshape(len(tokens), -1)
        key = rms(lin(e, p["key"]), p["norm_key"], H).reshape(-1, 4, H)
        query = rms(h, p["norm_query"], H).reshape(-1, 4, H)
        gate = mx.sum(key * query, axis=-1, keepdims=True) / math.sqrt(H)
        gate = mx.sqrt(mx.maximum(mx.abs(gate), 1e-6)) * mx.sign(gate)
        value = (mx.sigmoid(gate) * lin(e, p["value"])[:, None, :]).reshape(-1, 4 * H)
        history = mx.concatenate([s["ple_conv"], rms(value, p["norm_conv"], H)])
        keep = layer["ple_state"]
        part["ple_conv"] = lambda path: take(history, rows.tail(path, keep, keep))
        return value + conv_rows(
            history, p["conv"], rows, keep, self.config["ngram_size"]
        )

    def _rope(self, positions):
        angles = np.asarray(positions)[:, None] * self.inv_freq[None, :]
        both = lambda f: mx.array(
            np.concatenate([f(angles)] * 2, -1).astype(np.float32)
        )
        return both(np.cos), both(np.sin)

    def _delta(self, layer, s, x, rows, part):
        c = self.config
        heads, kh = c["linear_num_value_heads"], c["linear_num_key_heads"]
        kd, vd = c["linear_key_head_dim"], c["linear_value_head_dim"]
        matrix, (qkv_end, z_end, b_end, _) = layer["read"]
        R = len(rows.parents)
        if R > ENDS and np.all(rows.parents == np.arange(R) - 1):
            return self._delta_chain(layer, s, x, rows, part)
        read = lin(x, matrix)  # every projection of x in one pass over it
        history = mx.concatenate([s["conv"], read[:, :qkv_end]])
        keep = s["conv"].shape[0]
        part["conv"] = lambda path: take(history, rows.tail(path, keep, keep))
        taps = layer["conv"].shape[1]
        if R <= ENDS:
            # A few rows: the layer in one launch; the state is folded for
            # the row the committed path ends at.
            back = np.stack([rows.back(taps - 1 - j, keep) for j in range(taps)])
            S = s["S"]
            gated, state = delta_few(
                S,
                s["conv"],
                read,
                mx.array(back.astype(np.uint32)),
                layer["conv"],
                mx.array(rows.within.astype(np.float32)),
                layer["dt"],
                layer["decay"],
                layer["norm"],
                (kh, kd, heads, vd),
            )
            part["S"] = state
            return lin(gated, layer["out"])
        beta = mx.sigmoid(read[:, z_end:b_end])
        g = decay(read[:, b_end:], layer["dt"], layer["decay"])
        back = np.stack([rows.back(taps - 1 - j, keep) for j in range(taps)])
        within = mx.array(rows.within.astype(np.float32))
        cum = within @ g  # [R, heads] log decay from the state to row i
        S = s["S"]
        # The rule writes the state after each row for a few rows (any of
        # them may end the committed path), after the last row for many.
        ends = R if R <= ENDS else 1
        gated, k, delta, states = delta_rows(
            S,
            history,
            mx.array(back.astype(np.uint32)),
            layer["conv"],
            read[:, qkv_end:z_end],
            beta,
            cum,
            within,
            layer["norm"],
            (kh, kd, heads, vd),
            ends,
        )

        def commit(path):
            if not path:
                return S
            last = path[-1]
            if last >= R - ends:
                return states[last - (R - ends)]
            at = mx.array(path)
            decay = cum.T  # [heads, R]
            scale = mx.exp(decay[:, last : last + 1] - decay[:, at])[:, :, None]
            keys = mx.repeat(k[:, at], heads // kh, axis=0)
            return (
                mx.exp(decay[:, last])[:, None, None] * S
                + (keys * scale).transpose(0, 2, 1) @ delta[:, at]
            )

        part["S"] = commit
        return lin(gated, layer["out"])

    def _delta_chain(self, layer, s, x, rows, part):
        """A chain of more rows than a kernel walks at once (what a prompt
        adds), as matrix products. Its first rows can be committed."""
        c = self.config
        heads, kh = c["linear_num_value_heads"], c["linear_num_key_heads"]
        kd, vd = c["linear_key_head_dim"], c["linear_value_head_dim"]
        matrix, (qkv_end, z_end, b_end, _) = layer["read"]
        # Every projection of x in one pass over it, read where it lies.
        read = weights.chunk(x, matrix)
        R, keep = len(rows.parents), s["conv"].shape[0]
        beta = mx.sigmoid(read[:, z_end:b_end].astype(mx.float32))
        g = decay(read[:, b_end:].astype(mx.float32), layer["dt"], layer["decay"])
        gated, state = delta_chain(
            s["S"],
            s["conv"],
            read,
            (qkv_end, z_end),
            layer["conv"],
            beta,
            mx.cumsum(g, axis=0),
            layer["norm"],
            (kh, kd, heads, vd),
        )

        def kept(path):
            rows = prefix(path)
            history = [s["conv"], read[max(rows - keep, 0) : rows, :qkv_end]]
            return mx.concatenate(history).astype(mx.float32)[-keep:]

        def prefix(path):
            assert list(path) == list(range(len(path))), "a chain commits its start"
            return len(path)

        part["conv"] = kept
        part["S"] = lambda path: state(prefix(path)) if path else s["S"]
        return lin(gated, layer["out"])

    def _attention(self, layer, s, x, T, rows, part, rope):
        c = self.config
        R = x.shape[0]
        nh, kvh, hd = c["num_attention_heads"], c["num_key_value_heads"], c["head_dim"]
        group, id_ = c["indexer_compress_ratio"], c["indexer_head_dim"]
        positions = T + rows.depth
        cos, sin = rope

        matrix, (q_end, k_end, v_end, _) = layer["read"]
        read = lin(x, matrix)  # every projection of x in one pass over it
        qg = read[:, :q_end].reshape(R, nh, 2 * hd)
        q = rotate(rms(qg[..., :hd], layer["q_norm"]), cos[:, None], sin[:, None])
        gate = qg[..., hd:].reshape(R, nh * hd)
        k = rotate(
            rms(read[:, q_end:k_end].reshape(R, kvh, hd), layer["k_norm"]),
            cos[:, None],
            sin[:, None],
        )
        v = read[:, k_end:v_end].reshape(R, kvh, hd)
        # The rows go into the storage past the state's own. The store takes
        # the written arrays, so the old ones have no other holder and the
        # write happens in place.
        store = s["store"]
        keys = store["k"] = written(store["k"], k.transpose(1, 0, 2)[None], T, 2)
        values = store["v"] = written(store["v"], v.transpose(1, 0, 2)[None], T, 2)

        # Indexer: score blocks of `group` tokens by a compressed key; a row
        # attends to its best blocks and to the tokens of its own open block.
        # A row that ends a block compresses it from the rows above it, so
        # each branch of a tree sees its own blocks.
        iq = read[:, v_end:]
        n_q = c["indexer_n_heads"]
        index_q = rotate(
            rms(iq[:, : n_q * id_].reshape(R, n_q, id_), layer["index_q"]),
            cos[:, None],
            sin[:, None],
        )
        done, open_ = divmod(T, group)  # committed complete blocks; open tokens
        raw = mx.concatenate([s["tail"], iq[:, n_q * id_ :]])
        closing = np.nonzero((positions + 1) % group == 0)[0]  # rows ending a block
        groups = store["groups"]
        members = np.stack([rows.back(d, open_)[closing] for d in range(group)], 1)
        if len(closing):
            gcos, gsin = self._rope(positions[closing] + 1 - group)
            mean = mx.mean(take(raw, members), axis=1)
            fresh = rotate(rms(mean, layer["index_k"]), gcos, gsin)
            groups = store["groups"] = written(groups, fresh, done, 0)
        count = done + len(closing)

        def stored(path):
            """The shared storage holding this forward's rows along `path`."""
            ended = [f for f, row in enumerate(closing) if row in path]
            store["k"] = along(keys, T, path, 2)
            store["v"] = along(values, T, path, 2)
            store["groups"] = along(groups, done, ended, 0)
            return store

        part["store"] = stored
        part["tail"] = lambda path: take(
            raw, rows.tail(path, open_, (open_ + len(path)) % group)
        )

        budget = c["indexer_budget"] // group
        chain = bool(np.all(rows.parents == np.arange(R) - 1))
        if count <= budget and R <= ATTEND_ROWS:
            # Every block fits the budget: a row sees all that came before it.
            out = self._attend(q, keys, values, rows.seen(T))
            return lin(out * mx.sigmoid(gate), layer["o"])
        if count <= budget and chain:
            mask = "causal"
        elif count <= budget:
            mask = np.ones((R, T + R), dtype=bool)
            mask[:, T:] = rows.within
            mask = mx.array(mask)
        else:
            # Its own open block (static), its chosen committed blocks and its
            # chosen blocks among those this forward closes (on the GPU).
            # Many blocks score exactly 0 (every head below 0). Which of
            # those fill the budget would be arbitrary, and a forward of other
            # rows could choose others and say something else; they rank
            # below the others, the earliest first, as the reference does
            # when asked to be deterministic. (Two positive scores tied at
            # the cutoff, once in 10^5 selections, stay arbitrary.)
            first_open = ((positions + 1) // group * group)[:, None]
            near = np.zeros((R, open_ + R), dtype=bool)
            near[:, :open_] = done * group + np.arange(open_)[None, :] >= first_open
            near[:, open_:] = rows.within & (positions[None, :] >= first_open)
            scores = mx.maximum(index_q @ groups[:count].T, 0).sum(axis=1)
            if R <= ATTEND_ROWS:
                # A few rows: the blocks chosen and their tokens named in one
                # launch (see attend_pick.metal).
                fresh = np.zeros((R, max(len(closing), 1)), dtype=bool)
                fresh[:, : len(closing)] = rows.within[:, closing]
                spans = np.zeros((max(len(closing), 1), open_ + R), dtype=bool)
                np.put_along_axis(spans[: len(closing)], members, True, axis=1)
                dims = [count, budget, done, open_, len(closing), R]
                index = _pick(
                    inputs=[
                        mx.array(dims, dtype=mx.uint32),
                        scores,
                        mx.array(fresh),
                        mx.array(near),
                        mx.array(spans),
                    ],
                    template=[("GROUP", group), ("THREADS", CHOOSERS)],
                    grid=(CHOOSERS, R, 1),
                    threadgroup=(CHOOSERS, 1, 1),
                    output_shapes=[(R, budget * group + open_ + R)],
                    output_dtypes=[mx.uint32],
                )[0]
                out = self._attend(q, keys, values, index)
                return lin(out * mx.sigmoid(gate), layer["o"])
            valid = np.ones((R, count), dtype=bool)
            valid[:, done:] = rows.within[:, closing]
            rank = mx.where(scores > 0, scores, -1.0 - mx.arange(count))
            rank = mx.where(mx.array(valid), rank, -mx.inf)
            # Many rows: chosen on the GPU, where a sort would wait for it.
            chosen = _chosen(
                inputs=[mx.array([count, budget], dtype=mx.uint32), rank],
                template=[("GROUP", CHOOSERS)],
                grid=(CHOOSERS, R, 1),
                threadgroup=(CHOOSERS, 1, 1),
                output_shapes=[(R, count)],
                output_dtypes=[mx.bool_],
            )[0]
            near = mx.array(near)
            if len(closing):
                spans = np.zeros((len(closing), open_ + R), dtype=np.float32)
                np.put_along_axis(spans, members, 1.0, axis=1)
                fresh = chosen[:, done:]
                near = near | (fresh.astype(mx.float32) @ mx.array(spans) > 0)
            mask = mx.concatenate(
                [mx.repeat(chosen[:, :done], group, axis=1), near], axis=1
            )
        kind = HALF if R >= weights.WIDE else mx.float32
        q = q.transpose(1, 0, 2)[None].astype(kind)
        keys = keys[:, :, : T + R].astype(kind)
        values = values[:, :, : T + R].astype(kind)
        # Rows a block at a time, each over the tokens up to its last row:
        # the rows of a long chunk's first block skip the keys after it.
        out = mx.concatenate(
            [
                mx.fast.scaled_dot_product_attention(
                    q[:, :, a : a + ATTEND_BLOCK],
                    keys[:, :, : T + a + ATTEND_BLOCK],
                    values[:, :, : T + a + ATTEND_BLOCK],
                    scale=hd**-0.5,
                    mask=mask
                    if isinstance(mask, str)
                    else mask[a : a + ATTEND_BLOCK, : T + a + ATTEND_BLOCK],
                )
                for a in range(0, R, ATTEND_BLOCK)
            ],
            axis=2,
        )
        out = out[0].transpose(1, 0, 2).reshape(R, nh * hd)
        return lin(out * mx.sigmoid(gate), layer["o"])

    def _attend(self, q, keys, values, index):
        """Attention of a few rows, each over the stored tokens `index` names
        for it (NONE where it has fewer), read where they lie."""
        R, nh, hd = q.shape
        count = index.shape[1]
        kvh = self.config["num_key_value_heads"]
        # Heads sharing keys share a simdgroup once rows fill the GPU.
        g = nh // kvh if R >= SHARED_ROWS else 1
        shape = [("NH", nh), ("KVH", kvh), ("HD", hd), ("G", g)]
        scores = _scores(
            inputs=[q, keys, index],
            template=[*shape, ("SHARE", SHARE)],
            grid=(32 * -(-count // SHARE), nh // g, R),
            threadgroup=(32, 1, 1),
            output_shapes=[(R, nh, count)],
            output_dtypes=[mx.float32],
        )[0]
        return _values(
            inputs=[mx.softmax(scores, axis=-1), values, index],
            template=[*shape, ("WIDE", WIDE)],
            grid=(32 * -(-hd // WIDE), nh // g, R),
            threadgroup=(32, 1, 1),
            output_shapes=[(R, nh * hd)],
            output_dtypes=[mx.float32],
        )[0]

    def _moe(self, layer, x):
        top = self.config["num_experts_per_tok"]
        matrix, (routes, _) = layer["scores"]
        own, own_down = layer["shared"][0], layer["shared_down"]
        if x.shape[0] <= ROUTE_ROWS and experts.fused(layer["gate"], own, own_down):
            # A few rows: the routes and the experts in four launches, the
            # shared expert as one more route.
            index, weight = experts.route(x, matrix, top)
            gate, up, down = layer["gate"], layer["up"], layer["down"]
            return experts.routed(x, gate, up, down, index, weight, own, own_down)
        scores = lin(x, matrix)
        logits = scores[:, :routes]
        index = mx.argpartition(-logits, top - 1, axis=-1)[:, :top]
        # Softmax over the experts, then renormalized over the chosen ones:
        # the same as a softmax over the chosen logits.
        weight = mx.softmax(mx.take_along_axis(logits, index, axis=-1), axis=-1)
        gate, up, down = layer["gate"], layer["up"], layer["down"]
        if isinstance(gate, Packed) and experts.fits(gate, down):
            R = x.shape[0]
            if GROUPED and R >= weights.WIDE and R not in TILED_BETWEEN:
                out = experts.grouped(x, gate, up, down, index, weight, mx.bfloat16)
            elif R >= TILED_ROWS:
                real = "half" if R >= weights.WIDE and HALF_TILES else "float"
                out = experts.tiled(
                    x.astype(mx.float32), gate, up, down, index, weight, real
                )
            else:
                out = experts.routed(x, gate, up, down, index, weight)
        else:
            each = x[:, None, None, :]  # one row against each of its experts
            y = silu(lin(each, gate[index])) * lin(each, up[index])
            out = mx.sum(lin(y, down[index])[:, :, 0, :] * weight[:, :, None], axis=1)
        matrix, (inter, _) = layer["shared"]
        gu = lin(x, matrix)
        shared = lin(gated(gu, inter), layer["shared_down"])
        return with_shared(out, scores[:, routes:], shared)


class Head:
    """The checkpoint's own one-layer draft head (MTP). Row p pairs the
    trunk's streams at position p with the token that followed and predicts
    the token after that one; fed its own streams and its own pick, it drafts
    further. It keeps its own attention state over the whole context, which
    is only ever committed from the trunk's streams.

    transformers has no forward for it; this follows vLLM, SGLang, llama.cpp
    and mlx-vlm, which agree.
    """

    def __init__(self, model, weights):
        self.model = model
        self.layers = [model._layer(weights, "mtp.layers.0.", "full_attention", False)]
        w = lambda name: weights[f"mtp.{name}.weight"]
        self.mixer = model._residual(
            lambda n: weights["mtp." + n], "hyper_connection_mixer."
        )
        self.norm_streams, self.fc_streams = w("pre_fc_norm_hidden"), w("fc_hidden")
        self.norm_token, self.fc_token = w("pre_fc_norm_embedding"), w("fc_embedding")

    def state(self):
        return State(self.model, self.layers)

    def forward(self, state, streams, tokens, parents=None):
        m = self.model
        rows = Rows(np.arange(len(tokens)) - 1 if parents is None else parents)
        token = lin(
            rms(embedding(m.embed, mx.array(tokens)), self.norm_token), self.fc_token
        )
        # One norm over all four streams, then the same projection of each.
        h = lin(
            rms(streams, self.norm_streams).reshape(-1, 4, m.hidden), self.fc_streams
        )
        h = (h + token[:, None, :]).reshape(len(tokens), -1)
        return m._run(self.layers, self.mixer, state, tokens, rows, h)

    def draft(self, state, streams, token, count, sure=0.0, more=0.0):
        """Up to `count` greedy tokens after `token`, which followed the row
        whose streams these are.

        A draft is kept while the head's probability that it and the drafts
        before it all hold stays at `sure` or above, and the head goes on to
        another while that probability stays at `more` or above: a draft
        costs a step of the head and a verified row, which an unlikely one
        does not repay. Without either the steps stay on the GPU (the head
        reads no n-gram table, so needs no token on the CPU) until the list
        is read."""
        m, vocab = self.model, self.model.drafting_head()
        drafted, token, held = [], mx.array([token]), 1.0
        for _ in range(count):
            pending = self.forward(state, streams, token)
            state, streams = pending.commit([0]), pending.streams
            del pending  # Before the next forward: see Pending.
            # Scored by the drafts' copy of the output matrix, not the
            # checkpoint's (the forward's own logits are never computed).
            x = m._mix(self.mixer, streams)[0].astype(mx.float32)
            logits = lin(x, vocab)
            token = mx.argmax(logits, axis=-1)
            if sure or more:
                best = mx.max(logits, axis=-1)
                held *= mx.exp(best - mx.logsumexp(logits, axis=-1)).item()
            if held < sure:
                break
            drafted.append(token)
            if held < more:
                break
        return mx.concatenate(drafted).tolist() if drafted else []
