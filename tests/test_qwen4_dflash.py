"""The Qwen4 DFlash draft on a tiny random checkpoint: block rows depend only
on the rows before them, and a selector that adds nothing picks each row's
best token."""

import json
import tempfile
import unittest
from pathlib import Path

import mlx.core as mx
import numpy as np

from dari_engine.engines.qwen4.dflash import DFlash

HIDDEN, VOCAB, LAYERS, TAPS, RANK = 64, 50, 2, 3, 8
HEADS, KV_HEADS, HEAD_DIM, INTER, BLOCK, MASK = 4, 2, 16, 96, 4, 49


class Target:
    """What the draft reads from the target: its embedding and its head."""

    def __init__(self, rng):
        self.embed = mx.array(rng.standard_normal((VOCAB, HIDDEN)).astype(np.float32))
        self.head = self.head_rows = mx.array(
            rng.standard_normal((VOCAB, HIDDEN)).astype(np.float32)
        )

    def drafting_head(self):
        return self.head


def checkpoint(directory, rng, successor=True, hidden=HIDDEN, vocab=VOCAB):
    """A random draft for a target of `hidden` channels and `vocab` tokens."""

    def r(*shape, scale=0.1):
        return mx.array((rng.standard_normal(shape) * scale).astype(np.float32))

    w = {
        "fc.weight": r(hidden, TAPS * hidden),
        "hidden_norm.weight": mx.ones(hidden),
        "norm.weight": mx.ones(hidden),
        "candidate_selector.hidden_projection.weight": r(RANK, hidden),
        "candidate_selector.predecessor_codebook": r(vocab, RANK),
        "candidate_selector.successor_codebook": r(vocab, RANK)
        if successor
        else mx.zeros((vocab, RANK)),
    }
    for i in range(LAYERS):
        p, a = f"layers.{i}.", f"layers.{i}.self_attn."
        w |= {
            p + "input_layernorm.weight": mx.ones(hidden),
            p + "post_attention_layernorm.weight": mx.ones(hidden),
            a + "q_norm.weight": mx.ones(HEAD_DIM),
            a + "k_norm.weight": mx.ones(HEAD_DIM),
            a + "q_proj.weight": r(HEADS * HEAD_DIM, hidden),
            a + "k_proj.weight": r(KV_HEADS * HEAD_DIM, hidden),
            a + "v_proj.weight": r(KV_HEADS * HEAD_DIM, hidden),
            a + "o_proj.weight": r(hidden, HEADS * HEAD_DIM),
            p + "mlp.gate_proj.weight": r(INTER, hidden),
            p + "mlp.up_proj.weight": r(INTER, hidden),
            p + "mlp.down_proj.weight": r(hidden, INTER),
        }
        for conv in ("attention_conv", "mlp_conv"):
            identity = np.zeros((2, 2, hidden), np.float32)
            identity[:, 0] = 1  # This row's own channels, nothing from the row before.
            w[p + conv + ".base_kernel"] = mx.array(identity)
            w[p + conv + ".kernel_projection.weight"] = r(4 * hidden // 16, hidden)
    mx.save_safetensors(str(Path(directory) / "model.safetensors"), w)
    config = {
        "num_hidden_layers": LAYERS,
        "num_attention_heads": HEADS,
        "num_key_value_heads": KV_HEADS,
        "head_dim": HEAD_DIM,
        "sliding_window": 16,
        "rope_theta": 1e7,
        "dflash_config": {
            "block_size": BLOCK,
            "target_layer_ids": [1, 2, 3],
            "mask_token_id": MASK,
            "selector_top_k": 5,
        },
    }
    (Path(directory) / "config.json").write_text(json.dumps(config))


class Draft(unittest.TestCase):
    def setUp(self):
        self.rng = np.random.default_rng(0)
        self.target = Target(self.rng)
        self.features = mx.array(
            self.rng.standard_normal((10, TAPS * HIDDEN)).astype(np.float32)
        )

    def load(self, **kwargs):
        with tempfile.TemporaryDirectory() as d:
            checkpoint(d, self.rng, **kwargs)
            return DFlash(d, self.target)

    def test_a_causal_block_row_reads_only_the_rows_before_it(self):
        flash = self.load()
        context = flash.context(self.features)
        rows = flash.rows(context, 10, 7)
        # The anchor row does not depend on which token the anchor is not:
        # replace the mask rows' token and the anchor row stays put.
        flash.mask = 3
        other = flash.rows(context, 10, 7)
        np.testing.assert_allclose(np.array(rows[0]), np.array(other[0]), atol=1e-5)
        self.assertGreater(float(mx.abs(rows[1:] - other[1:]).max()), 1e-3)

    def test_a_selector_that_adds_nothing_picks_each_rows_best(self):
        flash = self.load(successor=False)
        context = flash.context(self.features)
        self.assertEqual(
            flash.propose(context, 10, 7), flash.propose(context, 10, 7, select=False)
        )
        self.assertEqual(len(flash.propose(context, 10, 7)), BLOCK - 1)


if __name__ == "__main__":
    unittest.main()
