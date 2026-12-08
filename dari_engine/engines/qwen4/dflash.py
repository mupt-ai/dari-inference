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

import json
from pathlib import Path

import mlx.core as mx

from .weights import Packed, join, lin
from .weights import rows as embedding

GROUP = 16  # Channels that share a convolution coefficient.


PACKED = 1 << 19  # From this many values a matrix is held in 8 bits.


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


def narrow(head, step=1 << 14):
    """A packed vocabulary head on a 4-bit grid, some rows at a time: all of
    it in float32 at once would be two gigabytes."""
    parts = []
    for at in range(0, head.shape[0], step):
        rows = head[slice(at, at + step)]
        full = mx.dequantize(rows.weight, rows.scales, rows.biases, rows.group, rows.bits)
        part = mx.quantize(full, group_size=64, bits=4)
        mx.eval(part)
        parts.append(part)
    weight, scales, biases = (mx.concatenate(field) for field in zip(*parts))
    scales, biases = scales.astype(mx.float32), biases.astype(mx.float32)
    mx.eval(weight, scales, biases)
    return Packed(weight, scales, biases, 4, 64)


class Window:
    """The draft's keys and values, a pair per layer, for the committed
    positions it still attends to: the last `sliding_window` of `pos`. The
    newest positions wait in `tail` as target features until the draft next
    reads the window (`DFlash.keys`), so that rounds another draft takes
    cost this one nothing. What it stands for never changes: a state kept
    for later needs no copy."""

    def __init__(self, layers=(), pos=0, tail=()):
        self.layers, self.pos, self.tail = list(layers), pos, tail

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

        # The drafts are scored by the target's vocabulary head, half a
        # gigabyte a block as the target reads it. A draft is only a guess:
        # a 4-bit copy scores it in half the traffic.
        head = model.head
        packed = isinstance(head, Packed) and head.bits > 4 and head.shape[1] % 128 == 0
        self.head = narrow(head) if packed else None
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
                    "q": t(a + "q_proj.weight"),
                    "k": t(a + "k_proj.weight"),
                    "v": t(a + "v_proj.weight"),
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
        s = "candidate_selector."
        self.hidden_projection = w[s + "hidden_projection.weight"]
        # A row per token and read a few rows a block: kept as stored.
        self.predecessor = stored[s + "predecessor_codebook"]
        self.successor = stored[s + "successor_codebook"]
        mx.eval(
            [
                getattr(m, f)
                for m in (self.fc, *(m for layer in self.layers for m in layer.values()))
                if isinstance(m, Packed)
                for f in ("weight", "scales", "biases")
            ],
            self.predecessor,
            self.successor,
        )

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
            k = self._rope(
                self._heads(lin(c, layer["k"]), self.kv_heads, layer["k_norm"]), first
            )
            v = self._heads(lin(c, layer["v"]), self.kv_heads)
            out.append((k, v))
        return out

    def state(self):
        return Window()

    def read(self, window, taps, count=None):
        """The window after the next committed positions: one per row of the
        forward whose streams after the tapped layers are `taps`, or its
        first `count` rows. A position's feature under a tapped layer L is
        what layer L + 1 reads from the streams L left."""
        model = self.model
        features = mx.concatenate(
            [
                model._mix(model.layers[L + 1]["attn_hc"], taps[L][:count])[0]
                for L in self.layer_ids
            ],
            axis=1,
        )
        return Window(
            window.layers, window.pos + features.shape[0], (*window.tail, features)
        )

    def keys(self, window):
        """The window's keys and values, those of its waiting positions
        computed and kept."""
        if window.tail:
            features = mx.concatenate(window.tail)
            new = self.context(features, window.pos - features.shape[0])
            if window.layers:
                new = [
                    tuple(mx.concatenate(both, axis=2) for both in zip(old, fresh))
                    for old, fresh in zip(window.layers, new)
                ]
            window.layers = [
                tuple(z[:, :, -self.window :] for z in pair) for pair in new
            ]
            window.tail = ()
        return window.layers

    def _convolve(self, x, delta, base):
        rows = x.shape[0]
        groups = x.reshape(rows, -1, GROUP)
        taps = base.reshape(2, -1, GROUP)[None] + delta[..., None]  # [rows, 2, g, 16]
        before = mx.concatenate([mx.zeros_like(groups[:1]), groups[:-1]])
        return (taps[:, 0] * groups + taps[:, 1] * before).reshape(x.shape)

    def rows(self, context, position, token):
        """The block's final hidden rows for `token` (pending, at `position`)
        and the mask rows after it; `context` is that of `context()` for the
        positions just before `position`."""
        B = self.block
        ids = mx.array([token] + [self.mask] * (B - 1))
        x = embedding(self.model.embed, ids)
        width = context[0][0].shape[2]
        inner = (
            mx.where(mx.tril(mx.ones((B, B))) > 0, 0.0, -mx.inf)
            if self.causal
            else mx.zeros((B, B))
        )
        mask = mx.concatenate([mx.zeros((B, width)), inner], axis=1)
        stream = mx.zeros_like(x)
        for layer, (ck, cv) in zip(self.layers, context):
            stream = stream + x
            h = norm(stream, layer["input"])
            kernel = lin(h, layer["attention_kernel"]).reshape(B, 2, 2, -1)
            h = self._convolve(h, kernel[:, 0], layer["attention_taps"][0])
            q = self._rope(
                self._heads(lin(h, layer["q"]), self.heads, layer["q_norm"]), position
            )
            k = self._rope(
                self._heads(lin(h, layer["k"]), self.kv_heads, layer["k_norm"]),
                position,
            )
            v = self._heads(lin(h, layer["v"]), self.kv_heads)
            a = mx.fast.scaled_dot_product_attention(
                q,
                mx.concatenate([ck, k], axis=2),
                mx.concatenate([cv, v], axis=2),
                scale=self.head_dim**-0.5,
                mask=mask,
            )
            a = lin(a.transpose(0, 2, 1, 3).reshape(B, -1), layer["o"])
            a = self._convolve(a, kernel[:, 1], layer["attention_taps"][1])
            stream = stream + a
            h = norm(stream, layer["post"])
            kernel = lin(h, layer["mlp_kernel"]).reshape(B, 2, 2, -1)
            h = self._convolve(h, kernel[:, 0], layer["mlp_taps"][0])
            gu = lin(h, layer["gate_up"])
            g, u = gu[:, : gu.shape[1] // 2], gu[:, gu.shape[1] // 2 :]
            x = lin(g * mx.sigmoid(g) * u, layer["down"])
            x = self._convolve(x, kernel[:, 1], layer["mlp_taps"][1])
        return norm(stream + x, self.norm)

    def propose(self, context, position, token, depth=None, select=True):
        """Greedy drafts after `token`: the selector's path through each row's
        top candidates, or (without `select`) each row's own best token."""
        return self.sure(context, position, token, depth, select)[0]

    def draft(self, window, token, depth=None):
        """(drafts after `token`, how sure the draft is of each: the
        probability it gives the token among all it could have said)."""
        return self.sure(self.keys(window), window.pos, token, depth)

    def sure(self, context, position, token, depth=None, select=True):
        depth = depth or self.block - 1
        rows = self.rows(context, position, token)[1 : depth + 1]
        logits = lin(rows, self.head or self.model.head_rows)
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
        odds = mx.exp(unary - total[:, None])
        mx.eval(scores, ids, odds)
        at, out, sure = 0, [], []
        scores, ids, odds = scores.tolist(), ids.tolist(), odds.tolist()
        for slot in range(depth):
            row = scores[slot][at]
            at = max(range(len(row)), key=row.__getitem__)
            out.append(ids[slot][at])
            sure.append(odds[slot][at])
        return out, sure
