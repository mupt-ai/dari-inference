"""A DFlash 2 draft for Qwen4 (the layout of SpecForge's `DFlash2DraftModel`,
as in `RadixArk/Qwen4-35B-A3B-Dflash2`): five transformer layers draft a
block in one forward, the pending token and seven mask rows, which attend to
keys built from the target's features at the committed positions. Each
sublayer's input and output pass a two-tap convolution along the block whose
coefficients come from the row itself; the target's vocabulary head scores
the rows and a low-rank selector walks one path through each row's top
candidates. See inkling/dflash.py for the same draft on Inkling.

The draft's matrices are a gigabyte in float32 and a block reads them all:
they are held in 8 bits, where a block is a quarter of the memory traffic and
drafts the same tokens (see experiments/qwen4_dflash_decode.py).
"""

import heapq
import json
from pathlib import Path

import mlx.core as mx
import numpy as np

from . import weights
from .experts import shader
from .weights import Packed, join, lin
from .weights import rows as embedding

GROUP = 16  # Channels that share a convolution coefficient.


PACKED = 1 << 19  # From this many values a matrix is held in 8 bits.

_draft_rows = mx.fast.metal_kernel(
    name="qwen4_draft_rows",
    input_names=["a", "w", "scales", "biases"],
    output_names=["out"],
    source=shader("draft_rows.metal"),
)


def dlin(x, w, split=1, ch=2):
    """x @ w' for up to 8 draft rows using half-input, float32-accumulated
    8x8 matrix tiles where `w` is packed in 4 or 8 bits."""
    if not isinstance(w, Packed):
        return x @ mx.swapaxes(w, -1, -2)
    m, k = x.shape
    n = w.shape[0]
    if (
        weights.DECODE_HALF
        and 1 <= m <= 8
        and w.group == 64
        and w.bits in (4, 8)
        and (w.bits == 4 or n >= 16384)
    ):
        return weights.half_qmm(x, w).astype(mx.float32)
    if (
        1 <= m <= 8
        and w.group == 64
        and w.bits in (4, 8)
        and n >= 1024
        and k % (512 // w.bits) == 0
    ):
        return _draft_rows(
            inputs=[x, w.weight, w.scales, w.biases],
            template=[
                ("M", m),
                ("K", k),
                ("N", n),
                ("BITS", w.bits),
                ("SPLIT", split),
                ("CH", ch),
            ],
            grid=(32 * split * -(-n // (8 * ch)), 1, 1),
            threadgroup=(32 * split, 1, 1),
            output_shapes=[(m, n)],
            output_dtypes=[mx.float32],
        )[0]
    return lin(x, w)


def norm(x, weight, eps=1e-6):
    return mx.fast.rms_norm(x, weight, eps)


def top(logits, count, chunk=512):
    """The `count` largest of each row, unordered. A sort runs on the CPU and
    a row is the whole vocabulary: the largest lie in the `count` chunks with
    the largest peaks, so the sorts are of the peaks and of those chunks."""
    rows, width = logits.shape
    if width % chunk or width // chunk <= count:
        return mx.argpartition(-logits, count - 1, axis=-1)[:, :count]
    peaks = logits.reshape(rows, -1, chunk).max(axis=-1)
    chunks = mx.argpartition(-peaks, count - 1, axis=-1)[:, :count]
    within = (chunks[:, :, None] * chunk + mx.arange(chunk)).reshape(rows, -1)
    near = mx.take_along_axis(logits, within, axis=-1)
    best = mx.argpartition(-near, count - 1, axis=-1)[:, :count]
    return mx.take_along_axis(within, best, axis=-1)


class LookupIndex:
    """Online suffix automaton over a conversation's tokens, ported from Splash
    (Apache-2.0, github.com/incoai/splash), runtime/model/LookupProposals.{hpp,cpp}:
    finds the most recent earlier occurrence of the longest suffix of length in
    [MIN_MATCH, MAX_MATCH] in O(1) amortized time."""

    MIN_MATCH = 3
    MAX_MATCH = 64

    def __init__(self):
        self.tokens = []
        self.length = [0]
        self.link = [-1]
        self.edges = [{}]
        self.recent = [0]
        self.last = 0
        self.capped = 0
        self.match_len = 0
        self.match_end = 0

    def append(self, tokens):
        toks = self.tokens
        length = self.length
        link = self.link
        edges = self.edges
        recent = self.recent
        last = self.last
        capped = self.capped
        min_m, max_m = self.MIN_MATCH, self.MAX_MATCH
        m_len, m_end = self.match_len, self.match_end

        for tok in tokens:
            pos = len(toks)
            toks.append(tok)
            cur = len(length)
            length.append(length[last] + 1)
            link.append(0)
            edges.append({})
            recent.append(pos)

            st = last
            while st != -1 and tok not in edges[st]:
                edges[st][tok] = cur
                st = link[st]
            if st != -1:
                nxt = edges[st][tok]
                if length[st] + 1 == length[nxt]:
                    link[cur] = nxt
                else:
                    clone = len(length)
                    length.append(length[st] + 1)
                    link.append(link[nxt])
                    edges.append(edges[nxt].copy())
                    recent.append(recent[nxt])
                    while st != -1 and edges[st].get(tok) == nxt:
                        edges[st][tok] = clone
                        st = link[st]
                    link[nxt] = clone
                    link[cur] = clone
            last = cur

            if pos < max_m:
                capped = cur
            else:
                held = capped
                while length[link[held]] >= max_m:
                    held = link[held]
                if length[link[held]] == max_m - 1:
                    held = link[held]
                capped = edges[held][tok]

            rep = link[cur]
            rlen = length[rep]
            if rlen < min_m:
                m_len = 0
                m_end = 0
            else:
                m_len = max_m if rlen > max_m else rlen
                m_end = recent[capped if rlen > max_m else rep]

            st = capped
            while length[st] >= min_m:
                recent[st] = pos
                st = link[st]

        self.last = last
        self.capped = capped
        self.match_len = m_len
        self.match_end = m_end

    def proposals(self, count=15):
        if not self.match_len:
            return ()
        begin = self.match_end + 1
        return self.tokens[begin : begin + count]


# Empirical Bayes lookup acceptance prior table and decay constants ported from
# Splash (Apache-2.0, github.com/incoai/splash),
# runtime/model/LookupProposals.{hpp,cpp} (LookupAcceptance::kPrior):
# indexed as [length_bucket][depth_bucket][agreement] where
# length buckets: 3, 4-7, 8-15, 16-31, 32-63, 64+
# depth buckets:  0, 1, 2-3, 4-7, 8-15, 16+
# agreements:     0=Top, 1=Candidate, 2=Absent, 3=Unknown (past draft depth)
_LOOKUP_PRIOR = (
    (
        (0.966, 0.214, 0.125, 0.648),
        (0.973, 0.307, 0.232, 0.709),
        (0.980, 0.516, 0.559, 0.787),
        (0.979, 0.652, 0.732, 0.830),
        (0.973, 0.569, 0.551, 0.856),
        (0.979, 0.634, 0.617, 0.911),
    ),
    (
        (0.975, 0.249, 0.153, 0.749),
        (0.980, 0.349, 0.276, 0.798),
        (0.985, 0.564, 0.614, 0.857),
        (0.984, 0.694, 0.775, 0.888),
        (0.980, 0.616, 0.607, 0.906),
        (0.984, 0.678, 0.670, 0.943),
    ),
    (
        (0.981, 0.307, 0.163, 0.812),
        (0.985, 0.419, 0.292, 0.851),
        (0.989, 0.634, 0.633, 0.897),
        (0.988, 0.753, 0.789, 0.920),
        (0.985, 0.682, 0.626, 0.933),
        (0.989, 0.738, 0.688, 0.960),
    ),
    (
        (0.987, 0.327, 0.220, 0.867),
        (0.990, 0.441, 0.374, 0.896),
        (0.992, 0.655, 0.714, 0.929),
        (0.992, 0.770, 0.844, 0.946),
        (0.990, 0.702, 0.708, 0.955),
        (0.992, 0.756, 0.761, 0.973),
    ),
    (
        (0.995, 0.648, 0.439, 0.935),
        (0.996, 0.750, 0.624, 0.950),
        (0.997, 0.878, 0.874, 0.967),
        (0.997, 0.927, 0.937, 0.975),
        (0.996, 0.899, 0.871, 0.979),
        (0.997, 0.921, 0.898, 0.988),
    ),
    (
        (0.999, 0.955, 0.859, 0.993),
        (1.000, 0.972, 0.928, 0.995),
        (1.000, 0.988, 0.982, 0.997),
        (1.000, 0.993, 0.992, 0.997),
        (1.000, 0.990, 0.981, 0.998),
        (1.000, 0.993, 0.986, 0.999),
    ),
)
_LOOKUP_PRIOR_LABELS = 4.0
_LOOKUP_HALF_LIFE = 4096.0


class _LookupAcceptance:
    """Empirical Bayes acceptance rates for prompt-lookup proposals conditioned
    on (match length bucket, depth bucket, agreement with DFlash candidates)."""

    def __init__(self):
        self.accepted = np.zeros((6, 6, 4), dtype=np.float64)
        self.labels = np.zeros((6, 6, 4), dtype=np.float64)

    @staticmethod
    def length_bucket(length):
        return min(length.bit_length() - 2, 5)

    @staticmethod
    def depth_bucket(depth):
        return min(depth.bit_length(), 5)

    def rate(self, length, depth, agreement):
        l = self.length_bucket(length)
        d = self.depth_bucket(depth)
        acc = self.accepted[l, d, agreement]
        lab = self.labels[l, d, agreement]
        return float(
            (acc + _LOOKUP_PRIOR_LABELS * _LOOKUP_PRIOR[l][d][agreement])
            / (lab + _LOOKUP_PRIOR_LABELS)
        )

    def observe(self, length, agreements, accepted):
        if not agreements:
            return
        l = self.length_bucket(length)
        count = min(accepted + 1, len(agreements))
        decay = 2.0 ** (-count / _LOOKUP_HALF_LIFE)
        self.accepted *= decay
        self.labels *= decay
        for d in range(count):
            db = self.depth_bucket(d)
            ag = agreements[d]
            val = 1.0 if d < accepted else 0.0
            self.accepted[l, db, ag] += val
            self.labels[l, db, ag] += 1.0
            if ag != 3:
                self.accepted[l, db, 3] += val
                self.labels[l, db, 3] += 1.0


# Draft vocabulary subsets ported from Splash (Apache-2.0,
# github.com/incoai/splash), runtime/model/QwenHybridLayout.hpp
# (kQwenNarrowDraftVocabulary, kQwenDraftVocabulary) and
# runtime/model/DFlashDraft.cpp (DFlashDraft::vocabulary, kVocabularyWindow=64):
# Latin/code tokens lie below 95,744 (rounded to 95,936 so leading+tail is a
# multiple of top()'s 512 chunk and dlin's 32-channel grid), CJK below 148,288
# (rounded to 148,672), and chat/tool/thinking tokens in [248,000, 248,320).
_VOCAB_SIZE = 248320
_VOCAB_TAIL = 248000
_VOCAB_NARROW = 95936
_VOCAB_WIDE = 148672
_VOCAB_WINDOW = 64


class Window:
    """The draft's keys and values, a pair per layer, for the committed
    positions it still attends to: the last `sliding_window` of `pos`. The
    newest positions wait in `tail` as target features until the draft next
    reads the window (`DFlash.keys`), so that rounds another draft takes
    cost this one nothing. What it stands for never changes: a state kept
    for later needs no copy."""

    def __init__(self, layers=(), pos=0, tail=(), cursor=0, valid=None):
        self.layers, self.pos, self.tail = list(layers), pos, tail
        self.cursor = cursor
        self.valid = (
            (layers[0][0].shape[2] if layers else 0) if valid is None else valid
        )

    def copy(self):
        return self


class DFlash:
    def __init__(self, snapshot, model, causal=True):
        snapshot = Path(snapshot)
        config = json.loads((snapshot / "config.json").read_text())
        flash = config["dflash_config"]
        self.block = flash["block_size"]
        self.layer_ids = flash["target_layer_ids"]
        self.mask = flash["mask_token_id"]
        self.candidates = flash["selector_top_k"]
        self.window = config["sliding_window"]
        self.heads = config["num_attention_heads"]
        self.kv_heads = config["num_key_value_heads"]
        self.head_dim = config["head_dim"]
        self.theta = config["rope_theta"]
        self.causal = causal  # Rows of the block see only the rows before them.
        self.model = model
        stored = mx.load(str(snapshot / "model.safetensors"))
        w = {k: v.astype(mx.float32) for k, v in stored.items()}

        def t(name):
            """The matrix for `lin`: in 8 bits where it is large."""
            m = w[name]
            if m.size < PACKED or m.shape[1] % 256:
                return m
            return Packed(*mx.quantize(m, group_size=64, bits=8), 8, 64)

        self.head = model.drafting_head()
        if self.head.shape[0] == _VOCAB_SIZE:
            tail = self.head[_VOCAB_TAIL:]
            self._vocab_subsets = (
                (_VOCAB_NARROW, _VOCAB_TAIL, self.head[:_VOCAB_NARROW], tail),
                (_VOCAB_WIDE, _VOCAB_TAIL, self.head[:_VOCAB_WIDE], tail),
            )
        else:
            self._vocab_subsets = ()
        self.fc, self.hidden_norm, self.norm = (
            t("fc.weight"),
            w["hidden_norm.weight"],
            w["norm.weight"],
        )
        self.layers = []
        for i in range(config["num_hidden_layers"]):
            p, a = f"layers.{i}.", f"layers.{i}.self_attn."
            self.layers.append(
                {
                    "input": w[p + "input_layernorm.weight"],
                    "post": w[p + "post_attention_layernorm.weight"],
                    "q_norm": w[a + "q_norm.weight"],
                    "k_norm": w[a + "k_norm.weight"],
                    "qkv": join(
                        [t(a + "q_proj.weight"), t(a + "k_proj.weight"), t(a + "v_proj.weight")]
                    ),
                    "kv": join([t(a + "k_proj.weight"), t(a + "v_proj.weight")]),
                    "o": t(a + "o_proj.weight"),
                    # One read of a row for the gate and the up projection.
                    "gate_up": join(
                        [t(p + "mlp.gate_proj.weight"), t(p + "mlp.up_proj.weight")]
                    )[0],
                    "down": t(p + "mlp.down_proj.weight"),
                    "attention_taps": w[p + "attention_conv.base_kernel"],
                    "attention_kernel": t(
                        p + "attention_conv.kernel_projection.weight"
                    ),
                    "mlp_taps": w[p + "mlp_conv.base_kernel"],
                    "mlp_kernel": t(p + "mlp_conv.kernel_projection.weight"),
                }
            )
        B = self.block
        self._inner = (
            mx.where(mx.tril(mx.ones((B, B))) > 0, 0.0, -mx.inf)
            if self.causal
            else mx.zeros((B, B))
        ).astype(mx.bfloat16)
        self._inv_scale = mx.array(self.head_dim**-0.5, dtype=mx.bfloat16)
        self._buckets = tuple(
            sorted({min(c, self.window) for c in (256, 512, 1024, self.window)})
        )
        self._zero_masks = {
            c: mx.zeros((1, 1, 1, c), dtype=mx.bfloat16) for c in self._buckets
        }
        self._rows_raw, self._rows_compiled = self._make_rows()
        s = "candidate_selector."
        self.hidden_projection = w[s + "hidden_projection.weight"]
        # A row per token and read a few rows a block: kept as stored.
        self.predecessor = stored[s + "predecessor_codebook"]
        self.successor = stored[s + "successor_codebook"]
        self._lookup_acc = _LookupAcceptance()
        self._last_lookup = None
        mx.eval(
            [
                getattr(m, f)
                for m in (
                    self.fc,
                    *(
                        v[0] if isinstance(v, tuple) else v
                        for layer in self.layers
                        for v in layer.values()
                    ),
                )
                if isinstance(m, Packed)
                for f in ("weight", "scales", "biases")
            ],
            self.predecessor,
            self.successor,
            self._inner,
            self._inv_scale,
            *self._zero_masks.values(),
        )
        if weights.DECODE_HALF:
            half_sbs = []
            for mat in (
                self.head,
                *(
                    v[0] if isinstance(v, tuple) else v
                    for layer in self.layers
                    for v in layer.values()
                ),
            ):
                if isinstance(mat, Packed) and getattr(mat, "_half_sb", None) is None:
                    sb = (
                        mat.scales.astype(weights.WIDE_DTYPE),
                        mat.biases.astype(weights.WIDE_DTYPE),
                    )
                    mat._half_sb = sb
                    half_sbs.extend(sb)
            if half_sbs:
                mx.eval(*half_sbs)
            if isinstance(self.head, Packed) and hasattr(self.head, "_half_sb"):
                hs, hb = self.head._half_sb
                for n_lo, tail_start, head_lo, tail in self._vocab_subsets:
                    head_lo._half_sb = (hs[:n_lo], hb[:n_lo])
                    tail._half_sb = (hs[tail_start:], hb[tail_start:])
        if weights.INT8:
            from . import int8

            int8.prepare(self.layers)

    def _bucket(self, need):
        for cap in self._buckets:
            if need <= cap:
                return cap
        return self.window

    def _make_rows(self):
        """All draft layers fused into one compiled graph: passing RoPE offset
        as an array and a per-bucket context mask keeps shapes fixed across
        positions and context lengths with at most four compiled graphs."""
        B, kv_heads, heads = self.block, self.kv_heads, self.heads
        hd, share, theta = self.head_dim, heads // kv_heads, self.theta
        inner, inv_scale = self._inner, self._inv_scale
        layers, final_norm = self.layers, self.norm

        def run(x, pos_arr, mask, *flat_ctx):
            stream = mx.zeros_like(x)
            for i, layer in enumerate(layers):
                ck0, cv0 = flat_ctx[2 * i][0], flat_ctx[2 * i + 1][0]
                stream = stream + x
                h = norm(stream, layer["input"])
                kernel = lin(h, layer["attention_kernel"]).reshape(B, 2, 2, -1)
                h = self._convolve(h, kernel[:, 0], layer["attention_taps"][0])
                qkv_m, (q_end, k_end, _) = layer["qkv"]
                qkv = dlin(h, qkv_m, split=2)
                q = mx.fast.rope(
                    self._heads(qkv[:, :q_end], heads, layer["q_norm"]),
                    hd,
                    traditional=False,
                    base=theta,
                    scale=1.0,
                    offset=pos_arr,
                ).astype(mx.bfloat16)
                k = mx.fast.rope(
                    self._heads(qkv[:, q_end:k_end], kv_heads, layer["k_norm"]),
                    hd,
                    traditional=False,
                    base=theta,
                    scale=1.0,
                    offset=pos_arr,
                ).astype(mx.bfloat16)
                v = self._heads(qkv[:, k_end:], kv_heads).astype(mx.bfloat16)
                q = q.reshape(kv_heads, share * B, hd)
                k0, v0 = k[0], v[0]
                sc = (q @ ck0.swapaxes(-1, -2)) * inv_scale
                sb = (
                    (q @ k0.swapaxes(-1, -2)) * inv_scale
                ).reshape(kv_heads, share, B, B) + inner
                s = mx.softmax(
                    mx.concatenate(
                        [sc.reshape(kv_heads, share, B, -1) + mask, sb], axis=-1
                    ),
                    axis=-1,
                ).reshape(kv_heads, share * B, -1)
                a = (s[:, :, :-B] @ cv0 + s[:, :, -B:] @ v0).astype(mx.float32)
                a = a.reshape(heads, B, hd).transpose(1, 0, 2).reshape(B, -1)
                a = dlin(a, layer["o"], split=2)
                stream = stream + self._convolve(
                    a, kernel[:, 1], layer["attention_taps"][1]
                )
                h = norm(stream, layer["post"])
                kernel = lin(h, layer["mlp_kernel"]).reshape(B, 2, 2, -1)
                h = self._convolve(h, kernel[:, 0], layer["mlp_taps"][0])
                gu = dlin(h, layer["gate_up"], split=2)
                g, u = gu[:, : gu.shape[1] // 2], gu[:, gu.shape[1] // 2 :]
                x = dlin(g * mx.sigmoid(g) * u, layer["down"], split=2)
                x = self._convolve(x, kernel[:, 1], layer["mlp_taps"][1])
            return norm(stream + x, final_norm)

        return run, mx.compile(run)

    def _heads(self, x, n, weight=None):
        x = x.reshape(1, x.shape[0], n, self.head_dim)
        if weight is not None:
            x = norm(x, weight)
        return x.transpose(0, 2, 1, 3)

    def _rope(self, x, offset):
        return mx.fast.rope(
            x, self.head_dim, traditional=False, base=self.theta, scale=1.0, offset=offset
        )

    def context(self, features, first=0):
        """Keys and values of every layer for committed positions `first`,
        `first` + 1, ... from their target features [rows, taps * hidden]."""
        c = norm(lin(features, self.fc).astype(mx.float32), self.hidden_norm)
        out = []
        for layer in self.layers:
            kv_m, (k_end, _) = layer["kv"]
            kv = lin(c, kv_m)
            k = self._rope(
                self._heads(kv[:, :k_end], self.kv_heads, layer["k_norm"]), first
            ).astype(mx.bfloat16)
            v = self._heads(kv[:, k_end:], self.kv_heads).astype(mx.bfloat16)
            out.append((k, v))
        return out

    def state(self):
        return Window()

    def read(self, window, taps, count=None):
        """The window after the next committed positions: one per row of the
        forward whose streams after the tapped layers (or layer L + 1's already
        mixed attention inputs) are `taps`, or its first `count` rows."""
        model = self.model
        features = mx.concatenate(
            [
                taps[L][:count].astype(mx.float32)
                if taps[L].shape[-1] == model.hidden
                else model._mix(model.layers[L + 1]["attn_hc"], taps[L][:count])[0]
                for L in self.layer_ids
            ],
            axis=1,
        )
        return Window(
            window.layers,
            window.pos + features.shape[0],
            (*window.tail, features),
            window.cursor,
            window.valid,
        )

    def keys(self, window):
        """The window's keys and values, those of its waiting positions
        computed and kept in fixed-bucket ring buffers updated in place."""
        if not window.tail:
            return window.layers
        features = mx.concatenate(window.tail)
        n = features.shape[0]
        if n >= self.window:
            features = features[-self.window :]
            window.layers = self.context(features, window.pos - self.window)
            window.cursor = 0
            window.valid = self.window
            window.tail = ()
            return window.layers
        fresh = self.context(features, window.pos - n)
        old = window.layers
        valid, cursor = window.valid, window.cursor
        cap = old[0][0].shape[2] if old else 0
        if not old:
            new_cap = self._bucket(n)
            if n == new_cap:
                window.layers = fresh
            else:
                pad = mx.zeros(
                    (1, self.kv_heads, new_cap - n, self.head_dim), dtype=mx.bfloat16
                )
                window.layers = [
                    (mx.concatenate([fk, pad], axis=2), mx.concatenate([fv, pad], axis=2))
                    for fk, fv in fresh
                ]
            window.valid = n
            window.cursor = 0
        elif valid + n <= cap:
            at = mx.array([valid])
            window.layers = [
                (
                    mx.slice_update(ok, fk, at, (2,)),
                    mx.slice_update(ov, fv, at, (2,)),
                )
                for (ok, ov), (fk, fv) in zip(old, fresh)
            ]
            window.valid = valid + n
        elif cap < self.window:
            total = valid + n
            if total <= self.window:
                new_cap = self._bucket(total)
                pad = (
                    mx.zeros(
                        (1, self.kv_heads, new_cap - total, self.head_dim),
                        dtype=mx.bfloat16,
                    )
                    if total < new_cap
                    else None
                )
                window.layers = [
                    (
                        mx.concatenate(
                            [ok[:, :, :valid], fk] + ([pad] if pad is not None else []),
                            axis=2,
                        ),
                        mx.concatenate(
                            [ov[:, :, :valid], fv] + ([pad] if pad is not None else []),
                            axis=2,
                        ),
                    )
                    for (ok, ov), (fk, fv) in zip(old, fresh)
                ]
                window.valid = total
            else:
                drop = total - self.window
                window.layers = [
                    (
                        mx.concatenate([ok[:, :, drop:valid], fk], axis=2),
                        mx.concatenate([ov[:, :, drop:valid], fv], axis=2),
                    )
                    for (ok, ov), (fk, fv) in zip(old, fresh)
                ]
                window.valid = self.window
            window.cursor = 0
        else:
            write_at = valid if valid < self.window else cursor
            n1 = min(n, self.window - write_at)
            at1 = mx.array([write_at])
            if n1 == n:
                window.layers = [
                    (
                        mx.slice_update(ok, fk, at1, (2,)),
                        mx.slice_update(ov, fv, at1, (2,)),
                    )
                    for (ok, ov), (fk, fv) in zip(old, fresh)
                ]
            else:
                at0 = mx.array([0])
                window.layers = [
                    (
                        mx.slice_update(
                            mx.slice_update(ok, fk[:, :, :n1], at1, (2,)),
                            fk[:, :, n1:],
                            at0,
                            (2,),
                        ),
                        mx.slice_update(
                            mx.slice_update(ov, fv[:, :, :n1], at1, (2,)),
                            fv[:, :, n1:],
                            at0,
                            (2,),
                        ),
                    )
                    for (ok, ov), (fk, fv) in zip(old, fresh)
                ]
            window.valid = self.window
            window.cursor = (write_at + n) % self.window
        window.tail = ()
        return window.layers

    def _convolve(self, x, delta, base):
        rows = x.shape[0]
        groups = x.reshape(rows, -1, GROUP)
        taps = base.reshape(2, -1, GROUP)[None] + delta[..., None]  # [rows, 2, g, 16]
        before = mx.concatenate([mx.zeros_like(groups[:1]), groups[:-1]])
        return (taps[:, 0] * groups + taps[:, 1] * before).reshape(x.shape)

    def rows(self, context, position, token, valid=None):
        """The block's final hidden rows for `token` (pending, at `position`)
        and the mask rows after it; `context` is that of `context()` for the
        positions just before `position`."""
        B = self.block
        ids = mx.array([token] + [self.mask] * (B - 1))
        x = embedding(self.model.embed, ids)
        cap = context[0][0].shape[2]
        if valid is None:
            valid = cap
        if valid == cap:
            mask = self._zero_masks.get(cap)
            if mask is None:
                mask = mx.zeros((1, 1, 1, cap), dtype=mx.bfloat16)
        else:
            mask = (
                mx.where(mx.arange(cap) < valid, 0.0, -mx.inf)
                .astype(mx.bfloat16)
                .reshape(1, 1, 1, cap)
            )
        run = self._rows_compiled if cap in self._zero_masks else self._rows_raw
        flat = [z for pair in context for z in pair]
        return run(x, mx.array(position, dtype=mx.int32), mask, *flat)

    def propose(self, context, position, token, depth=None, select=True):
        """Greedy drafts after `token`: the selector's path through each row's
        top candidates, or (without `select`) each row's own best token."""
        return self.sure(context, position, token, depth, select)[0]

    def draft(self, window, token, depth=None):
        """(drafts after `token`, how sure the draft is of each: the
        probability it gives the token among all it could have said)."""
        return self.sure(self.keys(window), window.pos, token, depth, valid=window.valid)

    def sure(self, context, position, token, depth=None, select=True, valid=None):
        depth = depth or self.block - 1
        rows = self.rows(context, position, token, valid=valid)[1 : depth + 1]
        logits = dlin(rows, self.head, split=2, ch=4)
        total = mx.logsumexp(logits, axis=-1)
        if not select:
            best = mx.argmax(logits, axis=-1)
            odds = mx.exp(mx.max(logits, axis=-1) - total)
            return best.tolist(), odds.tolist()
        ids = top(logits, self.candidates)
        unary = mx.take_along_axis(logits, ids, axis=-1)
        anchor = mx.full((1, self.candidates), token, mx.int32)
        before = self.predecessor[mx.concatenate([anchor, ids[:-1].astype(mx.int32)])]
        before = before.astype(mx.float32) * (rows @ self.hidden_projection.T)[:, None]
        after = self.successor[ids].astype(mx.float32).swapaxes(-2, -1)
        # [depth, k, rank] and [depth, rank, k]
        scores = unary[:, None] + before @ after  # [slot, previous, candidate]
        unary_p = mx.exp(unary - total[:, None])
        mass = mx.minimum(unary_p.sum(axis=-1, keepdims=True), 1.0)
        cond_p = mx.softmax(scores, axis=-1) * mass[:, :, None]
        mx.eval(scores, ids, cond_p)
        at, out, sure = 0, [], []
        scores, ids, cond_p = scores.tolist(), ids.tolist(), cond_p.tolist()
        for slot in range(depth):
            row = scores[slot][at]
            nxt = max(range(len(row)), key=row.__getitem__)
            out.append(ids[slot][nxt])
            sure.append(cond_p[slot][at][nxt])
            at = nxt
        return out, sure

    def observe_tree(self, path, picks):
        """Feed the last verified tree's lookup outcome into lookup acceptance
        tracking."""
        if self._last_lookup is None:
            return
        tokens, parents, match_len, chain, agreements = self._last_lookup
        self._last_lookup = None
        verified = []
        accepted = 0
        row = 0
        for d, tok in enumerate(chain):
            child = None
            for i in range(row + 1, len(tokens)):
                if parents[i] == row and tokens[i] == tok:
                    child = i
                    break
            if child is None:
                break
            verified.append(agreements[d])
            if picks[row] != tok:
                break
            accepted += 1
            row = child
        if verified:
            self._lookup_acc.observe(match_len, verified, accepted)

    def _score_top(self, rows, recent=()):
        """Score `rows` over the narrowest vocabulary subset covering `recent`
        (last _VOCAB_WINDOW tokens), returning `(ids, unary, mass)` of the
        top-k candidates in descending unary order and their total probability
        mass over the scored vocabulary."""
        if recent and self._vocab_subsets:
            window = recent[-_VOCAB_WINDOW:]
            for leading, trailing, head_lo, head_hi in self._vocab_subsets:
                if all(t < leading or t >= trailing for t in window):
                    logits = mx.concatenate(
                        [dlin(rows, head_lo, split=2, ch=4), lin(rows, head_hi)],
                        axis=-1,
                    )
                    total = mx.logsumexp(logits, axis=-1)
                    cols = top(logits, self.candidates)
                    unary = mx.take_along_axis(logits, cols, axis=-1)
                    order = mx.argsort(-unary, axis=-1)
                    cols = mx.take_along_axis(cols, order, axis=-1)
                    unary = mx.take_along_axis(unary, order, axis=-1)
                    ids = mx.where(cols < leading, cols, cols + (trailing - leading))
                    mass = mx.minimum(
                        mx.exp(unary - total[:, None]).sum(axis=-1, keepdims=True), 1.0
                    )
                    return ids, unary, mass
        logits = dlin(rows, self.head, split=2, ch=4)
        total = mx.logsumexp(logits, axis=-1)
        ids = top(logits, self.candidates)
        unary = mx.take_along_axis(logits, ids, axis=-1)
        order = mx.argsort(-unary, axis=-1)
        ids = mx.take_along_axis(ids, order, axis=-1)
        unary = mx.take_along_axis(unary, order, axis=-1)
        mass = mx.minimum(
            mx.exp(unary - total[:, None]).sum(axis=-1, keepdims=True), 1.0
        )
        return ids, unary, mass

    def tree(
        self,
        window,
        token,
        max_rows,
        round_cost=None,
        depth=None,
        branch_cap=4,
        chain=(),
        match_len=0,
        recent=(),
    ):
        """Best-first verification tree `(tokens, parents)` rooted at `token`,
        merging mass-weighted DFlash2 selector branches with an optional
        prompt-lookup `chain` (up to `max_rows - 1` tokens) and trimming to the
        prefix size `n` maximizing `expected_tokens(n) / round_cost[n - 1]`
        (or full `max_rows` when `round_cost` is None). Tree expansion,
        sibling mass capping, and chain joining are ported from Splash
        (Apache-2.0, github.com/incoai/splash),
        runtime/metal/kernels/decode/sampling.metal (draft_select_tree)."""
        context = self.keys(window)
        draft_depth = min(depth or self.block - 1, self.block - 1)
        if max_rows <= 1 or (draft_depth <= 0 and not chain):
            self._last_lookup = None
            return [token], [-1]
        max_depth = min(max_rows - 1, max(draft_depth, len(chain)))
        if len(chain) > max_depth:
            chain = chain[:max_depth]
        rows = self.rows(context, window.pos, token, valid=window.valid)[
            1 : draft_depth + 1
        ]
        ids, unary, mass = self._score_top(rows, recent)
        anchor = mx.full((1, self.candidates), token, mx.int32)
        before = self.predecessor[mx.concatenate([anchor, ids[:-1].astype(mx.int32)])]
        before = before.astype(mx.float32) * (rows @ self.hidden_projection.T)[:, None]
        after = self.successor[ids].astype(mx.float32).swapaxes(-2, -1)
        scores = unary[:, None] + before @ after
        cond_p = mx.softmax(scores, axis=-1) * mass[:, :, None]
        mx.eval(ids, cond_p)
        ids_l, cond_l = ids.tolist(), cond_p.tolist()

        chain_rates = ()
        agreements = ()
        if chain and match_len >= LookupIndex.MIN_MATCH:
            lacc = self._lookup_acc
            agreements = []
            rates = []
            for d, ctok in enumerate(chain):
                if d >= draft_depth:
                    ag = 3
                    rate = lacc.rate(match_len, d, 3)
                elif ctok == ids_l[d][0]:
                    ag = 0
                    rate = lacc.rate(match_len, d, 0)
                else:
                    ag = 1 if ctok in ids_l[d] else 2
                    r_ex = lacc.rate(match_len, d, ag)
                    if match_len >= 8:
                        r_unk = lacc.rate(match_len, d, 3)
                        # On strong matches (match_len >= 8), when DFlash is
                        # confident in a different token (high top1_p) respect
                        # its disagreement; when uncertain/OOD (low top1_p),
                        # let lookup claim unassigned mass. Short 3..7 token
                        # syntax matches use exact disagreement to avoid
                        # inflating verify rows on code.
                        top1_p = max(cond_l[d][0])
                        rate = max(r_ex, r_unk * (1.0 - top1_p))
                    else:
                        rate = r_ex
                agreements.append(ag)
                rates.append(rate)
            chain_rates = rates
        else:
            chain = ()

        tokens, parents, expected = [token], [-1], [1.0]
        on_chain = [True]
        row_best = [1.0]
        children_map = {}
        heap = []
        seq = 0

        def expand(parent_id, slot, pred_idx, parent_score, chain_tok=-1, chain_rate=0.0):
            nonlocal seq
            row_p = cond_l[slot][pred_idx]
            ranked = sorted(range(len(row_p)), key=row_p.__getitem__, reverse=True)[
                :branch_cap
            ]
            left = max(1.0 - chain_rate, 0.0)
            reserved = chain_rate
            bound = parent_score
            for c in ranked:
                q = row_p[c]
                if q <= 0.0:
                    continue
                ctok = ids_l[slot][c]
                joins = ctok == chain_tok
                cap = (left + reserved) if joins else left
                own = min(q, cap)
                if joins:
                    left = max(cap - max(own, reserved), 0.0)
                    reserved = 0.0
                else:
                    left = max(left - own, 0.0)
                bound = min(bound, parent_score * own)
                if bound > 1e-4:
                    seq += 1
                    heapq.heappush(
                        heap, (-bound, seq, False, slot, parent_id, c, ctok)
                    )

        if draft_depth > 0:
            expand(
                0,
                0,
                0,
                1.0,
                chain[0] if chain else -1,
                chain_rates[0] if chain else 0.0,
            )
        if chain:
            seq += 1
            heapq.heappush(
                heap, (-chain_rates[0], seq, True, 0, 0, -1, chain[0])
            )

        while heap and len(tokens) < max_rows:
            neg_p, _, from_chain, slot, parent, cand, tok = heapq.heappop(heap)
            p = -neg_p
            key = (parent, tok)
            row = children_map.get(key)
            if row is None:
                row = len(tokens)
                children_map[key] = row
                tokens.append(tok)
                parents.append(parent)
                expected.append(expected[-1] + p)
                on_chain.append(
                    on_chain[parent] and slot < len(chain) and tok == chain[slot]
                )
                row_best.append(p)
            else:
                p = max(p, row_best[row])

            if slot + 1 >= max_depth:
                continue
            has_chain_child = on_chain[row] and (slot + 1 < len(chain))
            if not from_chain and slot + 1 < draft_depth:
                expand(
                    row,
                    slot + 1,
                    cand,
                    p,
                    chain[slot + 1] if has_chain_child else -1,
                    chain_rates[slot + 1] if has_chain_child else 0.0,
                )
            elif from_chain and slot + 1 < len(chain):
                nxt_p = p * chain_rates[slot + 1]
                if nxt_p > 1e-4:
                    seq += 1
                    heapq.heappush(
                        heap,
                        (
                            -nxt_p,
                            seq,
                            True,
                            slot + 1,
                            row,
                            -1,
                            chain[slot + 1],
                        ),
                    )

        if round_cost is None:
            best = len(tokens)
        else:
            best = max(
                range(1, len(tokens) + 1),
                key=lambda n: expected[n - 1] / round_cost[min(n, len(round_cost)) - 1],
            )
        tokens, parents = tokens[:best], parents[:best]
        self._last_lookup = (
            (tokens, parents, match_len, chain, agreements) if chain else None
        )
        return tokens, parents
