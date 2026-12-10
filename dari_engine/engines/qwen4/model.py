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

from . import experts, int8, streams, weights
from . import weights as weights_module
from .delta import MAX_ROWS
from .delta import SPAN as DELTA_SPAN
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

_pick_mark = mx.fast.metal_kernel(
    name="qwen4_attend_pick_mark",
    input_names=["dims", "scores", "fresh", "near", "spans"],
    output_names=["row_blk", "row_near"],
    source=experts.shader("attend_pick_mark.metal"),
)

_pack_union = mx.fast.metal_kernel(
    name="qwen4_attend_pack",
    input_names=["dims", "row_blk", "row_near"],
    output_names=["blk_id", "blk_mask", "num_blks", "near_mask"],
    source=experts.shader("attend_pack.metal"),
)

_FLASH_HEADER = """
METAL_FUNC float4 kv_load4(const device float *p) { return *(const device float4 *)p; }
METAL_FUNC float4 kv_load4(const device half *p) { return float4(*(const device half4 *)p); }
METAL_FUNC float4 kv_load4(const device bfloat16_t *p) {
    return float4(float(p[0]), float(p[1]), float(p[2]), float(p[3]));
}
"""

_flash_attend = mx.fast.metal_kernel(
    name="qwen4_attend_flash",
    input_names=[
        "dims",
        "q",
        "k",
        "v",
        "blk_id",
        "blk_mask",
        "num_blks",
        "near_mask",
    ],
    output_names=["pm", "pl", "po"],
    header=_FLASH_HEADER,
    source=experts.shader("attend_flash.metal"),
)

_flash_reduce = mx.fast.metal_kernel(
    name="qwen4_attend_reduce",
    input_names=["pm", "pl", "po", "gate"],
    output_names=["out"],
    source=experts.shader("attend_reduce.metal"),
)

_attend_prep = mx.fast.metal_kernel(
    name="qwen4_attend_prep",
    input_names=["read", "cos_t", "sin_t", "q_norm", "k_norm", "iq_norm"],
    output_names=["q_out", "gate", "k_out", "v_out", "iq_out"],
    source=experts.shader("attend_prep.metal"),
)

_chosen = mx.fast.metal_kernel(
    name="qwen4_attend_chosen",
    input_names=["dims", "rank"],
    output_names=["chosen"],
    source=experts.shader("attend_chosen.metal"),
)

_chain_chosen = mx.fast.metal_kernel(
    name="qwen4_attend_chain_chosen",
    input_names=["dims", "scores"],
    output_names=["chosen_bits"],
    source=experts.shader("attend_chain_chosen.metal"),
)

_chain_mask = mx.fast.metal_kernel(
    name="qwen4_attend_chain_mask",
    input_names=["dims", "chosen_bits"],
    output_names=["mask"],
    source=experts.shader("attend_chain_mask.metal"),
)

_attend_read = mx.fast.metal_kernel(
    name="qwen4_attend_read",
    input_names=["rows", "read", "q_norm", "k_norm", "iq_norm", "cos", "sin"],
    output_names=["q_out", "k_out", "kh_out", "v_out", "vh_out", "iq_out"],
    source=experts.shader("attend_read.metal"),
)

_attend_gate = mx.fast.metal_kernel(
    name="qwen4_attend_gate",
    input_names=["rows", "out", "gate"],
    output_names=["gated"],
    source=experts.shader("attend_gate.metal"),
)

_attend_gate_i8 = mx.fast.metal_kernel(
    name="qwen4_attend_gate_i8",
    input_names=["rows", "out", "gate"],
    output_names=["q", "scale"],
    source=experts.shader("attend_gate_i8.metal"),
)

_ple_gate = mx.fast.metal_kernel(
    name="qwen4_ple_gate",
    input_names=["kv", "h", "norm_key", "norm_query", "norm_conv"],
    output_names=["value", "normed"],
    source=experts.shader("ple_gate.metal"),
)

_ple_add_norm = mx.fast.metal_kernel(
    name="qwen4_ple_add_norm",
    input_names=["h", "value", "kept", "normed", "conv", "back", "norm"],
    output_names=["out", "n_out"],
    source=experts.shader("ple_add_norm.metal"),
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
    return out + gate * shared.astype(mx.float32)


@mx.compile
def rotate(x, cos, sin):
    """RoPE on the leading `cos.shape[-1]` dims of x; cos/sin broadcast."""
    n = cos.shape[-1]
    a, rest = x[..., :n], x[..., n:]
    half = mx.concatenate([-a[..., n // 2 :], a[..., : n // 2]], axis=-1)
    return mx.concatenate([a * cos + half * sin, rest], axis=-1)


@mx.compile
def _ple_value(key, query, val, scale):
    gate = mx.sum(key * query, axis=-1, keepdims=True) * scale
    gate = mx.sqrt(mx.maximum(mx.abs(gate), 1e-6)) * mx.sign(gate)
    return (mx.sigmoid(gate) * val[:, None, :]).reshape(val.shape[0], -1)


@mx.compile
def _conv_chain(history, weight, keep, dilation, count):
    taps = weight.shape[-1]
    out = 0
    for j in range(taps):
        start = keep - (taps - 1 - j) * dilation
        out = out + history[start : start + count] * weight[:, j]
    return silu(out)


class Rows:
    """How the rows of one forward hang together: `parents[i]` is the earlier
    row that row i continues, or -1 for the committed state."""

    def __init__(self, parents):
        self.parents = np.asarray(parents, dtype=np.int64)
        count = len(self.parents)
        self.chain = bool(np.array_equal(self.parents, np.arange(count) - 1))
        self.depth = np.zeros(count, dtype=np.int64)
        self.within = np.eye(count, dtype=bool)  # [i, j]: j is i or above it
        self.all = None  # `seen`, computed once for the layers of a forward.
        self._within_f32 = None
        self._delta_back = {}
        self._ple_back = {}
        for i, p in enumerate(self.parents):
            if p >= 0:
                self.depth[i] = self.depth[p] + 1
                self.within[i] |= self.within[p]

    def within_f32(self):
        if self._within_f32 is None:
            self._within_f32 = mx.array(self.within.astype(np.float32))
        return self._within_f32

    def delta_back(self, taps, keep):
        key = (taps, keep)
        arr = self._delta_back.get(key)
        if arr is None:
            back = np.stack([self.back(taps - 1 - j, keep) for j in range(taps)])
            arr = self._delta_back[key] = mx.array(back.astype(np.uint32))
        return arr

    def ple_back(self, taps, keep, dilation):
        key = (taps, keep, dilation)
        arr = self._ple_back.get(key)
        if arr is None:
            back = np.stack(
                [self.back((taps - 1 - j) * dilation, keep) for j in range(taps)]
            )
            arr = self._ple_back[key] = mx.array(back.astype(np.uint32))
        return arr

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
ENDS = 16  # Up to this many rows, DeltaNet runs in one launch without per-row state.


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
        self.half_pos = 0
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
        new.pos, new.half_pos, new.ids = self.pos, self.half_pos, self.ids
        new.layers = [
            {k: dict(v) if k == "store" else v for k, v in s.items()}
            for s in self.layers
        ]
        if hasattr(self, "pending_read"):
            new.pending_read = self.pending_read
        return new


class Pending:
    """Rows computed but not committed. `streams` is each row's residual
    streams before the last mix: what the draft head reads. It holds the
    attention storage its rows were written to: let go of it before the next
    forward, or that forward copies the storage to write its own rows."""

    def __init__(self, state, tokens, logits, streams, parts, taps=None, half_written=False):
        self.state, self.tokens, self.parts = state, tokens, parts
        self.logits, self.streams = logits, streams
        self.taps = taps  # Layer -> the streams after it (or pre-mixed input), when asked for.
        self.half_written = half_written

    def commit(self, path):
        """The state after the rows in `path`, a chain from the root."""
        path = list(path)
        old, new = self.state, State.__new__(State)
        new.pos = old.pos + len(path)
        new.half_pos = new.pos if self.half_written else min(old.half_pos, old.pos)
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
        gate_up = experts.join_experts(
            w(p + "mlp.experts.gate"), w(p + "mlp.experts.up")
        )
        if isinstance(gate_up, Packed):
            mx.eval(gate_up.weight, gate_up.scales, gate_up.biases)
            weights.pop(p + "mlp.experts.gate", None)
            weights.pop(p + "mlp.experts.up", None)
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
            "gate_up": gate_up,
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
                "kv": join([w(e + "key_proj.weight"), w(e + "value_proj.weight")]),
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
            want = i + CHUNK >= len(tokens)
            pending = self.forward(state, chunk, last=True, logits=want)
            state, logits = pending.commit(range(len(pending.tokens))), pending.logits
            del pending  # Before the next forward: see Pending.
            arrays = [logits] if logits is not None else []
            mx.eval(*arrays, *[v for s in state.layers for v in s.values()])
        return state, logits

    def forward(self, state, tokens, parents=None, last=False, taps=(), logits=True):
        """Logits for each token (for the last alone with `last`, or None when
        `logits=False`); `parents` makes the rows a tree (see Rows), and by
        default they are a chain. `taps` names layers whose output streams to
        keep (Pending.taps)."""
        rows = Rows(np.arange(len(tokens)) - 1 if parents is None else parents)
        h = mx.tile(embedding(self.embed, mx.array(tokens)), (1, 4))
        return self._run(self.layers, self.mixer, state, tokens, rows, h, last, taps, logits)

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

    def _run(self, layers, mixer, state, tokens, rows, h, last=False, taps=(), logits=True):
        H, count, parts, kept = self.hidden, len(tokens), [], {}
        rope = self._rope(state.pos + rows.depth)
        attn_ctx = self._attn_context(state.pos, rows) if count <= ATTEND_ROWS else None
        few_mix = 2 <= count <= MIX_TILED[1]
        mixers = [
            None if count <= MIX_TILED[1] and "ple" in layer else layer["attn_hc"]
            for layer in layers[1:]
        ] + [mixer if logits else None]
        half_io = weights.DECODE_HALF and few_mix and H >= 1024
        n = None  # The streams normalized for the next read, where a write left them.
        for layer, s, after in zip(layers, state.layers, mixers):
            part = {}
            if "ple" in layer:
                next_r = (
                    layer["attn_hc"]
                    if few_mix and streams.fits_tiled(layer["attn_hc"], H)
                    else None
                )
                h, n = self._ple(layer, s, state.ids, tokens, rows, h, part, next_r)
            x, inject = self._mix(layer["attn_hc"], h, n, half_out=half_io)
            if len(parts) - 1 in taps and "ple" not in layer:
                kept[len(parts) - 1] = x
            if layer["kind"] == "delta":
                x = self._delta(layer, s, x, rows, part)
            else:
                x = self._attention(
                    layer, s, x, state.pos, state.half_pos, rows, part, rope, attn_ctx
                )
            h, n = self._write(h, x, inject, layer["mlp_hc"])
            x, inject = self._mix(layer["mlp_hc"], h, n)
            x = self._moe(layer, x)
            h, n = self._write(h, x, inject, after)
            if len(parts) in taps and (
                len(parts) + 1 >= len(layers) or "ple" in layers[len(parts) + 1]
            ):
                kept[len(parts)] = h
            parts.append(lambda path, part=part: {k: f(path) for k, f in part.items()})
            if len(parts) % AHEAD == 0:
                # The GPU starts on these layers while the next are set up.
                mx.async_eval(h)
        out = None
        if logits:
            head_half = half_io and not last
            x = self._mix(mixer, h, n, half_out=head_half)[0]
            if not head_half and x.dtype != mx.float32:
                x = x.astype(mx.float32)
            if last:
                x = x[-1:]
            head = self.head_rows if len(x) >= 2 else self.head
            out = lin(x, head)
        half_written = count >= weights.WIDE and HALF != mx.float32
        return Pending(state, list(tokens), out, h, parts, kept or None, half_written)

    def _write(self, h, x, inject, r):
        """The streams after a layer wrote x into them and, where the next mix
        takes normalized streams, those normalized in the same pass."""
        H = self.hidden
        if r is not None and h.shape[0] >= weights.WIDE and streams.fits_wide(r, H):
            return streams.written(h, x, inject, r, H)
        if r is not None and 2 <= h.shape[0] <= MIX_TILED[1] and streams.fits_tiled(r, H):
            return streams.written(h, x, inject, r, H, mx.float32)
        if (
            r is None
            and h.shape[0] <= MIX_TILED[1]
            and H % 4 == 0
            and (H // 4) % min(H // 4, streams.GROUP) == 0
        ):
            return streams.written(h, x, inject, None, H, mx.float32)
        return write(h, x.astype(mx.float32) if x.dtype != mx.float32 else x, inject), None

    def _mix(self, r, h, n=None, half_out=False):
        """Read one vector from the streams; how much to write back to each."""
        H = self.hidden
        if streams.fits(r) and h.shape[0] == 1:
            return streams.mix(r, h, H)
        if 2 <= h.shape[0] <= MIX_TILED[1] and streams.fits_tiled(r, H):
            out_dtype = weights.WIDE_DTYPE if half_out else mx.float32
            return streams.tiled_mix(r, h, H, n, out_dtype=out_dtype)
        if h.shape[0] >= weights.WIDE and streams.fits_wide(r, H):
            return streams.wide(r, h, H, squashed, injection, n)
        n = rms(h, r["norm"], H)
        gate = mx.sigmoid(lin(squashed(lin(n, r["down"])), r["up"]))
        mixed = blend(gate, n, H)
        inject = injection(lin(n, r["inject"])) if "inject" in r else None
        return mixed, inject

    def _ngrams(self, p, context, tokens, rows):
        """The table rows of each token: by its bigram and trigram, hashed."""
        history = np.array(list(context) + list(tokens), dtype=np.uint64)
        if rows.chain:
            t0, t1, t2 = history[2:], history[1:-1], history[:-2]
        else:
            t0, t1, t2 = history[2:], history[rows.back(1, 2)], history[rows.back(2, 2)]
        t2 = t2.copy()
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

    def _ple(self, layer, s, context, tokens, rows, h, part, next_r=None):
        p, H = layer["ple"], self.hidden
        ids = self._ngrams(p, context, tokens, rows)
        e = p["table"].rows(ids).reshape(len(tokens), -1)
        kv_mat, (k_end, _) = p["kv"]
        kv = lin(e, kv_mat)
        count = len(tokens)
        keep = layer["ple_state"]
        threads = min(H // 4, 256)
        if (
            H % 4 == 0
            and threads > 0
            and (H // 4) % threads == 0
            and k_end == 4 * H
            and kv.shape[1] == 5 * H
        ):
            per = H // threads
            h_f32 = h if h.dtype == mx.float32 else h.astype(mx.float32)
            value, normed = _ple_gate(
                inputs=[
                    kv if kv.dtype == mx.float32 else kv.astype(mx.float32),
                    h_f32,
                    p["norm_key"],
                    p["norm_query"],
                    p["norm_conv"],
                ],
                template=[
                    ("H", H),
                    ("STREAMS", 4),
                    ("PER", per),
                    ("NK", p["norm_key"].size),
                    ("NQ", p["norm_query"].size),
                    ("NC", p["norm_conv"].size),
                ],
                grid=(threads * 4, count, 1),
                threadgroup=(threads, 1, 1),
                output_shapes=[(count, 4 * H), (count, 4 * H)],
                output_dtypes=[mx.float32, mx.float32],
            )
            if count <= MIX_TILED[1]:
                taps = p["conv"].shape[1]
                back = rows.ple_back(taps, keep, self.config["ngram_size"])
                do_norm = next_r is not None
                norm = next_r["norm"] if do_norm else h_f32
                h_out, n_out = _ple_add_norm(
                    inputs=[h_f32, value, s["ple_conv"], normed, p["conv"], back, norm],
                    template=[
                        ("H", H),
                        ("STREAMS", 4),
                        ("PER", per),
                        ("TAPS", taps),
                        ("KEEP", keep),
                        ("COUNT", count),
                        ("NORM", norm.size),
                        ("DO_NORM", int(do_norm)),
                    ],
                    grid=(threads * 4, count, 1),
                    threadgroup=(threads, 1, 1),
                    output_shapes=[(count, 4 * H), (count, 4 * H) if do_norm else (1,)],
                    output_dtypes=[mx.float32, mx.float32],
                )

                def ple_conv_commit(path, old=s["ple_conv"], fresh=normed, keep=keep):
                    n_path = len(path)
                    if list(path) == list(range(n_path)):
                        if n_path >= keep:
                            return fresh[n_path - keep : n_path]
                        if n_path == 0:
                            return old
                        return mx.concatenate([old[n_path:], fresh[:n_path]])
                    return take(
                        mx.concatenate([old, fresh]), rows.tail(path, keep, keep)
                    )

                part["ple_conv"] = ple_conv_commit
                return h_out, n_out if do_norm else None
            history = mx.concatenate([s["ple_conv"], normed])
        else:
            key = rms(kv[:, :k_end], p["norm_key"], H).reshape(-1, 4, H)
            query = rms(h, p["norm_query"], H).reshape(-1, 4, H)
            value = _ple_value(key, query, kv[:, k_end:], 1.0 / math.sqrt(H))
            history = mx.concatenate([s["ple_conv"], rms(value, p["norm_conv"], H)])
        if rows.chain:
            part["ple_conv"] = lambda path: (
                history[len(path) : len(path) + keep]
                if list(path) == list(range(len(path)))
                else take(history, rows.tail(path, keep, keep))
            )
            return h + (
                value
                + _conv_chain(history, p["conv"], keep, self.config["ngram_size"], count)
            ), None
        part["ple_conv"] = lambda path: take(history, rows.tail(path, keep, keep))
        return h + (
            value + conv_rows(history, p["conv"], rows, keep, self.config["ngram_size"])
        ), None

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
        if R > ENDS and rows.chain:
            return self._delta_chain(layer, s, x, rows, part)
        read = lin(x, matrix)  # every projection of x in one pass over it
        keep = s["conv"].shape[0]
        taps = layer["conv"].shape[1]
        if R <= ENDS:
            # A few rows: the layer in one launch; the state is folded for
            # the row the committed path ends at.
            S = s["S"]
            gated, state = delta_few(
                S,
                s["conv"],
                read,
                rows.delta_back(taps, keep),
                layer["conv"],
                rows.within_f32(),
                layer["dt"],
                layer["decay"],
                layer["norm"],
                (kh, kd, heads, vd),
            )
            fresh_conv = read[:, :qkv_end]

            def conv_commit(path, old=s["conv"], fresh=fresh_conv, keep=keep):
                n = len(path)
                if list(path) == list(range(n)):
                    if n >= keep:
                        return fresh[n - keep : n]
                    if n == 0:
                        return old
                    return mx.concatenate([old[n:], fresh[:n]])
                return take(mx.concatenate([old, fresh]), rows.tail(path, keep, keep))

            part["conv"] = conv_commit
            part["S"] = state
            return weights.lin_decode(gated, layer["out"])
        history = mx.concatenate([s["conv"], read[:, :qkv_end]])
        part["conv"] = lambda path: take(history, rows.tail(path, keep, keep))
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
        use_i8 = (
            weights.INT8
            and read.dtype != mx.float32
            and getattr(layer["out"], "int8", None) is not None
            and R <= DELTA_SPAN
            and vd % 32 == 0
            and heads % 4 == 0
        )
        gated, state = delta_chain(
            s["S"],
            s["conv"],
            read,
            (qkv_end, z_end),
            layer["conv"],
            layer["dt"],
            layer["decay"],
            layer["norm"],
            (kh, kd, heads, vd),
            quantize=use_i8,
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
        if use_i8:
            return int8.product_quantized(
                gated[0], gated[1], layer["out"], R, weights.WIDE_DTYPE
            )
        return weights.chunk(gated, layer["out"])

    def _attn_context(self, T, rows):
        """Per-forward attention index geometry shared across all attention layers
        for few-row decode (R <= ATTEND_ROWS)."""
        c = self.config
        R = len(rows.parents)
        group = c["indexer_compress_ratio"]
        budget = c["indexer_budget"] // group
        positions = T + rows.depth
        done, open_ = divmod(T, group)
        closing = np.nonzero((positions + 1) % group == 0)[0]
        members = np.stack([rows.back(d, open_)[closing] for d in range(group)], 1)
        grope = self._rope(positions[closing] + 1 - group) if len(closing) else None
        count = done + len(closing)
        ctx = {
            "positions": positions,
            "done": done,
            "open_": open_,
            "closing": closing,
            "members": members,
            "grope": grope,
            "count": count,
            "budget": budget,
            "chain": rows.chain,
            "dims_arr": mx.array(
                [count, budget, done, open_, len(closing), R], dtype=mx.uint32
            ),
        }
        if count <= budget:
            all_mask = (1 << R) - 1
            col_mask = (
                rows.within.T.astype(np.uint32) @ (1 << np.arange(R, dtype=np.uint32))
            )
            ctx["dense_near_mask"] = mx.array(
                np.concatenate([np.full(open_, all_mask, dtype=np.uint32), col_mask])
            )
            ctx["dummy"] = mx.zeros((1,), dtype=mx.uint32)
        else:
            first_open = ((positions + 1) // group * group)[:, None]
            near = np.zeros((R, open_ + R), dtype=bool)
            near[:, :open_] = done * group + np.arange(open_)[None, :] >= first_open
            near[:, open_:] = rows.within & (positions[None, :] >= first_open)
            fresh = np.zeros((R, max(len(closing), 1)), dtype=bool)
            fresh[:, : len(closing)] = rows.within[:, closing]
            spans = np.zeros((max(len(closing), 1), open_ + R), dtype=bool)
            np.put_along_axis(spans[: len(closing)], members, True, axis=1)
            ctx["fresh_arr"] = mx.array(fresh)
            ctx["near_arr"] = mx.array(near)
            ctx["spans_arr"] = mx.array(spans)
        return ctx

    def _attention(self, layer, s, x, T, half_pos, rows, part, rope, attn_ctx=None):
        c = self.config
        R = x.shape[0]
        nh, kvh, hd = c["num_attention_heads"], c["num_key_value_heads"], c["head_dim"]
        group, id_ = c["indexer_compress_ratio"], c["indexer_head_dim"]
        ctx = (
            attn_ctx
            if attn_ctx is not None
            else (self._attn_context(T, rows) if R <= ATTEND_ROWS else None)
        )
        positions = ctx["positions"] if ctx is not None else T + rows.depth
        cos, sin = rope

        matrix, (q_end, k_end, v_end, _) = layer["read"]
        kind = HALF if R >= weights.WIDE else mx.float32
        keep_half = R >= weights.WIDE and kind != mx.float32
        chain = rows.chain
        n_q = c["indexer_n_heads"]
        rope_d = cos.shape[-1]
        fused_read = (
            keep_half
            and chain
            and R > ATTEND_ROWS
            and hd % 32 == 0
            and hd <= 256
            and id_ <= hd
            and rope_d <= id_
            and rope_d % 2 == 0
        )
        store = s["store"]
        if fused_read:
            read = weights.chunk(x, matrix)
            rows_arr = mx.array([R], dtype=mx.uint32)
            q_sdpa, k_t, kh_t, v_t, vh_t, index_q = _attend_read(
                inputs=[
                    rows_arr,
                    read,
                    layer["q_norm"],
                    layer["k_norm"],
                    layer["index_q"],
                    cos,
                    sin,
                ],
                template=[
                    ("NH", nh),
                    ("KVH", kvh),
                    ("HD", hd),
                    ("NQ", n_q),
                    ("ID", id_),
                    ("ROPE", rope_d),
                    ("WIDTH", read.shape[1]),
                    ("OUT", kind),
                ],
                grid=(hd * (nh + 2 * kvh + n_q), R, 1),
                threadgroup=(hd, 1, 1),
                output_shapes=[
                    (1, nh, R, hd),
                    (1, kvh, R, hd),
                    (1, kvh, R, hd),
                    (1, kvh, R, hd),
                    (1, kvh, R, hd),
                    (R, n_q, id_),
                ],
                output_dtypes=[kind, mx.float32, kind, mx.float32, kind, kind],
            )
            gate, gate_width = read, read.shape[1]
            keys = store["k"] = written(store["k"], k_t, T, 2)
            values = store["v"] = written(store["v"], v_t, T, 2)
            if "kh" not in store or half_pos > T:
                empty_h = mx.zeros((1, kvh, 0, hd), dtype=kind)
                if T == 0:
                    kh = store["kh"] = written(empty_h, kh_t, 0, 2)
                    vh = store["vh"] = written(empty_h, vh_t, 0, 2)
                else:
                    kh = store["kh"] = written(empty_h, keys[:, :, : T + R].astype(kind), 0, 2)
                    vh = store["vh"] = written(empty_h, values[:, :, : T + R].astype(kind), 0, 2)
            elif half_pos < T:
                kh = store["kh"] = written(
                    store["kh"], keys[:, :, half_pos : T + R].astype(kind), half_pos, 2
                )
                vh = store["vh"] = written(
                    store["vh"], values[:, :, half_pos : T + R].astype(kind), half_pos, 2
                )
            else:
                kh = store["kh"] = written(store["kh"], kh_t, T, 2)
                vh = store["vh"] = written(store["vh"], vh_t, T, 2)
            raw = mx.concatenate([s["tail"], read[:, v_end + n_q * id_ :].astype(mx.float32)])
        elif R <= ATTEND_ROWS and hd % 32 == 0 and id_ % 32 == 0 and hd >= id_:
            read = lin(x, matrix)  # every projection of x in one pass over it
            rot = cos.shape[-1]
            q, gate, k_t, v_t, index_q = _attend_prep(
                inputs=[
                    read,
                    cos,
                    sin,
                    layer["q_norm"],
                    layer["k_norm"],
                    layer["index_q"],
                ],
                template=[
                    ("NH", nh),
                    ("KVH", kvh),
                    ("HD", hd),
                    ("NQ", n_q),
                    ("ID", id_),
                    ("ROT", rot),
                    ("R", R),
                ],
                grid=(hd * (nh + kvh + n_q), R, 1),
                threadgroup=(hd, 1, 1),
                output_shapes=[
                    (R, nh, hd),
                    (R, nh * hd),
                    (1, kvh, R, hd),
                    (1, kvh, R, hd),
                    (R, n_q, id_),
                ],
                output_dtypes=[mx.float32] * 5,
            )
            gate_width, q_sdpa = 0, None
            keys = store["k"] = written(store["k"], k_t, T, 2)
            values = store["v"] = written(store["v"], v_t, T, 2)
            iq = read[:, v_end:]
            raw = mx.concatenate([s["tail"], iq[:, n_q * id_ :]])
        else:
            read = lin(x, matrix)  # every projection of x in one pass over it
            qg = read[:, :q_end].reshape(R, nh, 2 * hd)
            q = rotate(rms(qg[..., :hd], layer["q_norm"]), cos[:, None], sin[:, None])
            gate, gate_width, q_sdpa = qg[..., hd:].reshape(R, nh * hd), 0, None
            k = rotate(
                rms(read[:, q_end:k_end].reshape(R, kvh, hd), layer["k_norm"]),
                cos[:, None],
                sin[:, None],
            )
            v = read[:, k_end:v_end].reshape(R, kvh, hd)
            # The rows go into the storage past the state's own. The store takes
            # the written arrays, so the old ones have no other holder and the
            # write happens in place.
            k_t = k.transpose(1, 0, 2)[None]
            v_t = v.transpose(1, 0, 2)[None]
            keys = store["k"] = written(store["k"], k_t, T, 2)
            values = store["v"] = written(store["v"], v_t, T, 2)
            if keep_half:
                if "kh" not in store or half_pos > T:
                    empty_h = mx.zeros((1, kvh, 0, hd), dtype=kind)
                    kh = store["kh"] = written(empty_h, keys[:, :, : T + R].astype(kind), 0, 2)
                    vh = store["vh"] = written(empty_h, values[:, :, : T + R].astype(kind), 0, 2)
                elif half_pos < T:
                    kh = store["kh"] = written(
                        store["kh"], keys[:, :, half_pos : T + R].astype(kind), half_pos, 2
                    )
                    vh = store["vh"] = written(
                        store["vh"], values[:, :, half_pos : T + R].astype(kind), half_pos, 2
                    )
                else:
                    kh = store["kh"] = written(store["kh"], k_t.astype(kind), T, 2)
                    vh = store["vh"] = written(store["vh"], v_t.astype(kind), T, 2)

            # Indexer: score blocks of `group` tokens by a compressed key; a row
            # attends to its best blocks and to the tokens of its own open block.
            # A row that ends a block compresses it from the rows above it, so
            # each branch of a tree sees its own blocks.
            iq = read[:, v_end:]
            index_q = rotate(
                rms(iq[:, : n_q * id_].reshape(R, n_q, id_), layer["index_q"]),
                cos[:, None],
                sin[:, None],
            )
            raw = mx.concatenate([s["tail"], iq[:, n_q * id_ :]])
        done, open_ = (ctx["done"], ctx["open_"]) if ctx is not None else divmod(T, group)
        groups = store["groups"]
        if chain and R > ATTEND_ROWS:
            complete = raw.shape[0] // group
            if complete:
                gcos, gsin = self._rope(done * group + np.arange(complete) * group)
                mean = mx.mean(
                    raw[: complete * group].reshape(complete, group, -1), axis=1
                )
                fresh = rotate(rms(mean, layer["index_k"]), gcos, gsin)
                groups = store["groups"] = written(groups, fresh, done, 0)
            count = done + complete

            def stored(path):
                store["k"] = along(keys, T, path, 2)
                store["v"] = along(values, T, path, 2)
                store["groups"] = groups
                if keep_half:
                    store["kh"] = along(kh, T, path, 2)
                    store["vh"] = along(vh, T, path, 2)
                return store

            def tail_of(path):
                n_tok = open_ + len(path)
                return raw[(n_tok // group) * group : n_tok]
        else:
            if ctx is not None:
                closing, members, grope = ctx["closing"], ctx["members"], ctx["grope"]
            else:
                closing = np.nonzero((positions + 1) % group == 0)[0]
                members = np.stack([rows.back(d, open_)[closing] for d in range(group)], 1)
                grope = self._rope(positions[closing] + 1 - group) if len(closing) else None
            if len(closing):
                gcos, gsin = grope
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
                if keep_half:
                    store["kh"] = along(kh, T, path, 2)
                    store["vh"] = along(vh, T, path, 2)
                return store

            def tail_of(path):
                return take(raw, rows.tail(path, open_, (open_ + len(path)) % group))

        part["store"] = stored
        part["tail"] = tail_of

        budget = c["indexer_budget"] // group
        can_flash = (
            hd == 256
            and nh // kvh == 8
            and group == 4
            and R <= ATTEND_ROWS
            and done >= 64
        )
        if count <= budget and can_flash:
            # Every block fits the budget: attend over all committed blocks and
            # near tokens in one coalesced FlashDecoding pass across rows.
            dummy = ctx["dummy"]
            out = self._flash(
                q,
                keys,
                values,
                gate,
                ctx["dims_arr"],
                done,
                dummy,
                dummy,
                dummy,
                ctx["dense_near_mask"],
                dense=1,
            )
            return weights.lin_decode(out, layer["o"])
        if count <= budget and R <= ATTEND_ROWS:
            # Every block fits the budget: a row sees all that came before it.
            out = self._attend(q, keys, values, rows.seen(T))
            return weights.lin_decode(out * mx.sigmoid(gate), layer["o"])
        if count <= budget and chain:
            mask = "causal"
        elif count <= budget:
            mask = np.ones((R, T + R), dtype=bool)
            mask[:, T:] = rows.within
            mask = mx.array(mask)
        elif R <= ATTEND_ROWS:
            # A few rows: the blocks chosen and their tokens named in one
            # launch (or union-compacted for coalesced multi-row FlashDecoding).
            scores = mx.maximum(index_q @ groups[:count].T, 0).sum(axis=1)
            dims_arr = ctx["dims_arr"]
            fresh_arr, near_arr, spans_arr = (
                ctx["fresh_arr"],
                ctx["near_arr"],
                ctx["spans_arr"],
            )
            if can_flash:
                row_blk, row_near = _pick_mark(
                    inputs=[dims_arr, scores, fresh_arr, near_arr, spans_arr],
                    template=[("THREADS", CHOOSERS)],
                    grid=(CHOOSERS, R, 1),
                    threadgroup=(CHOOSERS, 1, 1),
                    output_shapes=[(R, max(done, 1)), (R, open_ + R)],
                    output_dtypes=[mx.uint8, mx.uint8],
                )
                cap = max(1, min(done, R * budget))
                blk_id, blk_mask, num_blks, near_mask = _pack_union(
                    inputs=[dims_arr, row_blk, row_near],
                    template=[("R", R)],
                    grid=(CHOOSERS, 1, 1),
                    threadgroup=(CHOOSERS, 1, 1),
                    output_shapes=[(cap,), (cap,), (1,), (open_ + R,)],
                    output_dtypes=[mx.uint32] * 4,
                )
                out = self._flash(
                    q,
                    keys,
                    values,
                    gate,
                    dims_arr,
                    done,
                    blk_id,
                    blk_mask,
                    num_blks,
                    near_mask,
                    dense=0,
                )
                return weights.lin_decode(out, layer["o"])
            index = _pick(
                inputs=[dims_arr, scores, fresh_arr, near_arr, spans_arr],
                template=[("GROUP", group), ("THREADS", CHOOSERS)],
                grid=(CHOOSERS, R, 1),
                threadgroup=(CHOOSERS, 1, 1),
                output_shapes=[(R, budget * group + open_ + R)],
                output_dtypes=[mx.uint32],
            )[0]
            out = self._attend(q, keys, values, index)
            return lin(out * mx.sigmoid(gate), layer["o"])
        elif chain:
            # A prompt chain: complete block b is always tokens [b*group, (b+1)*group).
            # 8-bit radix top-k on the GPU skips numpy valid/near/spans and fresh@spans.
            if keep_half:
                iq_h = index_q if index_q.dtype == kind else index_q.astype(kind)
                scores = (
                    mx.maximum(iq_h @ groups[:count].astype(kind).T, 0)
                    .sum(axis=1)
                    .astype(mx.float32)
                )
            else:
                scores = mx.maximum(index_q @ groups[:count].T, 0).sum(axis=1)
            words = (count + 31) // 32
            chosen_bits = _chain_chosen(
                inputs=[mx.array([count, budget, T, group, words], dtype=mx.uint32), scores],
                grid=(CHOOSERS, R, 1),
                threadgroup=(CHOOSERS, 1, 1),
                output_shapes=[(R, words)],
                output_dtypes=[mx.uint32],
            )[0]
            total = T + R
            mask = _chain_mask(
                inputs=[mx.array([total, T, group, words], dtype=mx.uint32), chosen_bits],
                grid=(total, R, 1),
                threadgroup=(min(total, 256), 1, 1),
                output_shapes=[(R, total)],
                output_dtypes=[mx.bool_],
            )[0]
        else:
            first_open = ((positions + 1) // group * group)[:, None]
            near = np.zeros((R, open_ + R), dtype=bool)
            near[:, :open_] = done * group + np.arange(open_)[None, :] >= first_open
            near[:, open_:] = rows.within & (positions[None, :] >= first_open)
            scores = mx.maximum(index_q @ groups[:count].T, 0).sum(axis=1)
            valid = np.ones((R, count), dtype=bool)
            valid[:, done:] = rows.within[:, closing]
            rank = mx.where(scores > 0, scores, -1.0 - mx.arange(count))
            rank = mx.where(mx.array(valid), rank, -mx.inf)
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
        q = q_sdpa if q_sdpa is not None else q.transpose(1, 0, 2)[None].astype(kind)
        keys_a = kh[:, :, : T + R] if keep_half else keys[:, :, : T + R]
        values_a = vh[:, :, : T + R] if keep_half else values[:, :, : T + R]
        # Rows a block at a time, each over the tokens up to its last row:
        # the rows of a long chunk's first block skip the keys after it.
        blocks = [
            mx.fast.scaled_dot_product_attention(
                q[:, :, a : a + ATTEND_BLOCK],
                keys_a[:, :, : T + a + ATTEND_BLOCK],
                values_a[:, :, : T + a + ATTEND_BLOCK],
                scale=hd**-0.5,
                mask=mask
                if isinstance(mask, str)
                else mask[a : a + ATTEND_BLOCK, : T + a + ATTEND_BLOCK],
            )
            for a in range(0, R, ATTEND_BLOCK)
        ]
        out = blocks[0] if len(blocks) == 1 else mx.concatenate(blocks, axis=2)
        if R >= weights.WIDE and hd % 32 == 0:
            rows_arr = mx.array([R], dtype=mx.uint32)
            o_proj = layer["o"]
            if weights.INT8 and getattr(o_proj, "int8", None) is not None and hd <= 256:
                padded = -(-R // int8.BM) * int8.BM
                q_out, s_out = _attend_gate_i8(
                    inputs=[rows_arr, out, gate],
                    template=[("NH", nh), ("HD", hd), ("WIDTH", gate_width)],
                    grid=(hd, padded, 1),
                    threadgroup=(hd, 1, 1),
                    output_shapes=[(padded, nh * hd), (padded,)],
                    output_dtypes=[mx.int8, mx.float32],
                )
                return int8.product_quantized(q_out, s_out, o_proj, R, weights.WIDE_DTYPE)
            gated_out = _attend_gate(
                inputs=[rows_arr, out, gate],
                template=[
                    ("NH", nh),
                    ("HD", hd),
                    ("WIDTH", gate_width),
                    ("OUT", weights.WIDE_DTYPE),
                ],
                grid=(nh * hd, R, 1),
                threadgroup=(min(hd, 256), 1, 1),
                output_shapes=[(R, nh * hd)],
                output_dtypes=[weights.WIDE_DTYPE],
            )[0]
            return weights.chunk(gated_out, o_proj)
        out = out[0].transpose(1, 0, 2).reshape(R, nh * hd)
        return weights.chunk(out * mx.sigmoid(gate), layer["o"])

    def _flash(
        self, q, keys, values, gate, dims, done, blk_id, blk_mask, num_blks, near_mask, dense
    ):
        """Split-K FlashDecoding over the union of chosen 4-token blocks and
        near tokens, fused with the output sigmoid gate."""
        R, nh, hd = q.shape
        kvh = self.config["num_key_value_heads"]
        group = self.config["indexer_compress_ratio"]
        splits = 16 if R <= 2 else 8
        rm = min(R, 2)
        r_groups = (R + rm - 1) // rm
        pm, pl, po = _flash_attend(
            inputs=[dims, q, keys, values, blk_id, blk_mask, num_blks, near_mask],
            template=[
                ("NH", nh),
                ("KVH", kvh),
                ("HD", hd),
                ("G", nh // kvh),
                ("GROUP", group),
                ("R", R),
                ("RM", rm),
                ("SPLITS", splits),
                ("DENSE", dense),
            ],
            grid=(256 * splits, kvh, r_groups),
            threadgroup=(256, 1, 1),
            output_shapes=[(R, nh, splits), (R, nh, splits), (R, nh, splits, hd)],
            output_dtypes=[mx.float32] * 3,
        )
        return _flash_reduce(
            inputs=[pm, pl, po, gate],
            template=[("NH", nh), ("HD", hd), ("SPLITS", splits)],
            grid=(hd // 4, nh, R),
            threadgroup=(64, 1, 1),
            output_shapes=[(R, nh * hd)],
            output_dtypes=[mx.float32],
        )[0]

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
        gate_up, down = layer["gate_up"], layer["down"]
        if x.shape[0] <= ROUTE_ROWS and experts.fused(gate_up, own, own_down):
            # A few rows: route, deduplicate active experts (shared expert
            # first) and run each active expert once for all rows that chose it.
            inter = gate_up.shape[1] // 2
            if (
                x.shape[0] >= (6 if weights.matrix_accelerator() else 2)
                and gate_up.shape[0] <= 256
                and gate_up.shape[0] % 32 == 0
                and inter % 128 == 0
                and x.shape[1] % 128 == 0
            ):
                return experts.fused_moe(
                    x, matrix, gate_up, None, down, own, own_down, top
                )
            index, weight = experts.route(x, matrix, top)
            return experts.routed(x, gate_up, None, down, index, weight, own, own_down)
        scores = lin(x, matrix)
        if routes % 32 == 0:
            index, weight, shared_w = experts.pick(scores, top)
        else:
            logits = scores[:, :routes]
            index = mx.argpartition(-logits, top - 1, axis=-1)[:, :top]
            # Softmax over the experts, then renormalized over the chosen ones:
            # the same as a softmax over the chosen logits.
            weight = mx.softmax(mx.take_along_axis(logits, index, axis=-1), axis=-1)
            shared_w = mx.sigmoid(scores[:, routes:])
        s_mat, (s_inter, _) = layer["shared"]
        gu = weights.chunk(x, s_mat)
        shared = weights.chunk(gated(gu, s_inter), layer["shared_down"])
        if isinstance(gate_up, Packed) and experts.fits(gate_up, down):
            R = x.shape[0]
            if GROUPED and R >= weights.WIDE and R not in TILED_BETWEEN:
                return experts.grouped(
                    x, gate_up, None, down, index, weight, mx.bfloat16, shared, shared_w
                )
            elif R >= TILED_ROWS:
                real = "half" if R >= weights.WIDE and HALF_TILES else "float"
                out_dtype = weights.WIDE_DTYPE if real == "half" else mx.float32
                return experts.tiled(
                    x.astype(mx.float32),
                    gate_up,
                    None,
                    down,
                    index,
                    weight,
                    real,
                    shared,
                    shared_w,
                    out_dtype,
                )
            else:
                out = experts.routed(x, gate_up, None, down, index, weight)
        else:
            inter = gate_up.shape[1] // 2
            each = x[:, None, None, :]  # one row against each of its experts
            y = silu(lin(each, gate_up[:, :inter][index])) * lin(
                each, gate_up[:, inter:][index]
            )
            out = mx.sum(lin(y, down[index])[:, :, 0, :] * weight[:, :, None], axis=1)
        return with_shared(out, shared_w, shared)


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
        c = model.config
        a = "mtp.layers.0.self_attn."
        idx_k = weights[a + "indexer.index_qk_proj.weight"][
            c["indexer_n_heads"] * c["indexer_head_dim"] :
        ]
        self.kv_read = join(
            [weights[a + "k_proj.weight"], weights[a + "v_proj.weight"], idx_k]
        )
        if weights_module.INT8:
            from . import int8

            int8.prepare(
                [self.layers, self.mixer, self.fc_streams, self.fc_token, self.kv_read[0]]
            )

    def state(self):
        return State(self.model, self.layers)

    def _embed(self, streams, tokens):
        m = self.model
        token = lin(
            rms(embedding(m.embed, mx.array(tokens)), self.norm_token), self.fc_token
        )
        # One norm over all four streams, then the same projection of each (2D so
        # wide chunks take the half/int8 path instead of float32).
        h = lin(
            rms(streams, self.norm_streams).reshape(-1, m.hidden), self.fc_streams
        ).reshape(-1, 4, m.hidden)
        return (h + token[:, None, :]).reshape(len(tokens), -1)

    def read(self, state, streams, tokens):
        """Advance the head's KV and indexer cache across a prompt chain
        without computing unused queries, attention outputs, MoE, or logits."""
        m, c = self.model, self.model.config
        layer, s = self.layers[0], state.layers[0]
        R, T = len(tokens), state.pos
        kvh, hd = c["num_key_value_heads"], c["head_dim"]
        group = c["indexer_compress_ratio"]
        h = self._embed(streams, tokens)
        x, _ = m._mix(layer["attn_hc"], h)
        matrix, (k_end, v_end, _) = self.kv_read
        kv = lin(x, matrix)
        cos, sin = m._rope(T + np.arange(R))
        k = rotate(
            rms(kv[:, :k_end].reshape(R, kvh, hd), layer["k_norm"]),
            cos[:, None],
            sin[:, None],
        )
        v = kv[:, k_end:v_end].reshape(R, kvh, hd)
        store = dict(s["store"])
        store["k"] = written(store["k"], k.transpose(1, 0, 2)[None], T, 2)
        store["v"] = written(store["v"], v.transpose(1, 0, 2)[None], T, 2)
        done, open_ = divmod(T, group)
        raw = mx.concatenate([s["tail"], kv[:, v_end:]])
        complete = raw.shape[0] // group
        if complete:
            gcos, gsin = m._rope(done * group + np.arange(complete) * group)
            mean = mx.mean(
                raw[: complete * group].reshape(complete, group, -1), axis=1
            )
            fresh = rotate(rms(mean, layer["index_k"]), gcos, gsin)
            store["groups"] = written(store["groups"], fresh, done, 0)
        tail = raw[complete * group :]
        new = State.__new__(State)
        new.pos = T + R
        new.half_pos = min(state.half_pos, T)
        new.ids = (state.ids + list(tokens))[-2:]
        new.layers = [{"store": store, "tail": tail}]
        return new

    def forward(self, state, streams, tokens, parents=None, last=False):
        m = self.model
        rows = Rows(np.arange(len(tokens)) - 1 if parents is None else parents)
        h = self._embed(streams, tokens)
        return m._run(self.layers, self.mixer, state, tokens, rows, h, last=last)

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
