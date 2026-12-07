"""A DFlash 2 draft for Qwen4 (the layout of SpecForge's `DFlash2DraftModel`,
as in `RadixArk/Qwen4-35B-A3B-Dflash2`): five transformer layers draft a
block in one forward, the pending token and seven mask rows, which attend to
keys built from the target's features at the committed positions. Each
sublayer's input and output pass a two-tap convolution along the block whose
coefficients come from the row itself; the target's vocabulary head scores
the rows and a low-rank selector walks one path through each row's top
candidates. See inkling/dflash.py for the same draft on Inkling.

Kept to what measuring acceptance needs: float32, the whole context window
recomputed per block (`context`), no ring of keys.
"""

import json
from pathlib import Path

import mlx.core as mx

from .weights import lin
from .weights import rows as embedding

GROUP = 16  # Channels that share a convolution coefficient.


def norm(x, weight, eps=1e-6):
    return mx.fast.rms_norm(x, weight, eps)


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
        w = {
            k: v.astype(mx.float32)
            for k, v in mx.load(str(snapshot / "model.safetensors")).items()
        }
        t = lambda name: w[name].T  # noqa: E731  x @ W' as x @ t(W)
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
                    "gate": t(p + "mlp.gate_proj.weight"),
                    "up": t(p + "mlp.up_proj.weight"),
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
        self.state = t(s + "hidden_projection.weight")
        self.predecessor = w[s + "predecessor_codebook"]
        self.successor = w[s + "successor_codebook"]
        mx.eval(self.__dict__)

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
        c = norm(features @ self.fc, self.hidden_norm)
        out = []
        for layer in self.layers:
            k = self._rope(self._heads(c @ layer["k"], self.kv_heads, layer["k_norm"]), first)
            v = self._heads(c @ layer["v"], self.kv_heads)
            out.append((k, v))
        return out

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
            kernel = (h @ layer["attention_kernel"]).reshape(B, 2, 2, -1)
            h = self._convolve(h, kernel[:, 0], layer["attention_taps"][0])
            q = self._rope(self._heads(h @ layer["q"], self.heads, layer["q_norm"]), position)
            k = self._rope(self._heads(h @ layer["k"], self.kv_heads, layer["k_norm"]), position)
            v = self._heads(h @ layer["v"], self.kv_heads)
            a = mx.fast.scaled_dot_product_attention(
                q,
                mx.concatenate([ck, k], axis=2),
                mx.concatenate([cv, v], axis=2),
                scale=self.head_dim**-0.5,
                mask=mask,
            )
            a = a.transpose(0, 2, 1, 3).reshape(B, -1) @ layer["o"]
            a = self._convolve(a, kernel[:, 1], layer["attention_taps"][1])
            stream = stream + a
            h = norm(stream, layer["post"])
            kernel = (h @ layer["mlp_kernel"]).reshape(B, 2, 2, -1)
            h = self._convolve(h, kernel[:, 0], layer["mlp_taps"][0])
            g, u = h @ layer["gate"], h @ layer["up"]
            x = (g * mx.sigmoid(g) * u) @ layer["down"]
            x = self._convolve(x, kernel[:, 1], layer["mlp_taps"][1])
        return norm(stream + x, self.norm)

    def propose(self, context, position, token, depth=None, select=True):
        """Greedy drafts after `token`: the selector's path through each row's
        top candidates, or (without `select`) each row's own best token."""
        depth = depth or self.block - 1
        rows = self.rows(context, position, token)[1 : depth + 1]
        logits = lin(rows, self.model.head_rows if depth >= 2 else self.model.head)
        if not select:
            return mx.argmax(logits, axis=-1).tolist()
        ids = mx.argpartition(-logits, self.candidates - 1, axis=-1)[:, : self.candidates]
        unary = mx.take_along_axis(logits, ids, axis=-1)
        anchor = mx.full((1, self.candidates), token, mx.int32)
        before = self.predecessor[mx.concatenate([anchor, ids[:-1].astype(mx.int32)])]
        before = before * (rows @ self.state)[:, None]  # [depth, k, rank]
        after = self.successor[ids].swapaxes(-2, -1)  # [depth, rank, k]
        scores = unary[:, None] + before @ after  # [slot, previous, candidate]
        at, out = 0, []
        scores, ids = scores.tolist(), ids.tolist()
        for slot in range(depth):
            row = scores[slot][at]
            at = max(range(len(row)), key=row.__getitem__)
            out.append(ids[slot][at])
        return out
