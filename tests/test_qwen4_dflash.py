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

    def test_tree_builds_valid_rooted_tree_bounded_by_max_rows(self):
        from dari_engine.engines.qwen4.dflash import Window

        flash = self.load()
        context = flash.context(self.features)
        win = Window(context, pos=10)
        flat = tuple(20.0 + 0.5 * i for i in range(10))
        tokens, parents = flash.tree(win, 7, max_rows=10, round_cost=flat)
        self.assertEqual(tokens[0], 7)
        self.assertEqual(parents[0], -1)
        self.assertLessEqual(len(tokens), 10)
        self.assertEqual(len(tokens), len(parents))
        for i in range(1, len(tokens)):
            self.assertTrue(0 <= parents[i] < i)
        # A steep cost cliff after 4 rows trims the tree to <=4 rows.
        cliff = (20.0, 21.0, 22.0, 23.0, 200.0, 210.0, 220.0, 230.0, 240.0, 250.0)
        trimmed, _ = flash.tree(win, 7, max_rows=10, round_cost=cliff)
        self.assertLessEqual(len(trimmed), 4)

    def test_lookup_index_matches_longest_most_recent_suffix(self):
        from dari_engine.engines.qwen4.dflash import LookupIndex

        idx = LookupIndex()
        seq = self.rng.integers(0, 5, size=200).tolist()
        for i, tok in enumerate(seq):
            idx.append((tok,))
            best_len, best_end = 0, 0
            for end in range(i - 1, 1, -1):
                l = 0
                while l < LookupIndex.MAX_MATCH and end - l >= 0 and seq[end - l] == seq[i - l]:
                    l += 1
                if l >= LookupIndex.MIN_MATCH and l > best_len:
                    best_len, best_end = l, end
            self.assertEqual((idx.match_len, idx.match_end), (best_len, best_end))
            if best_len:
                self.assertEqual(
                    list(idx.proposals(8)), seq[best_end + 1 : min(best_end + 9, i + 1)]
                )
            else:
                self.assertEqual(idx.proposals(8), ())

    def test_hybrid_tree_extends_past_block_depth_and_deduplicates_siblings(self):
        from dari_engine.engines.qwen4.dflash import Window

        flash = self.load()
        context = flash.context(self.features)
        win = Window(context, pos=10)
        # Strong 64-token lookup match extends past draft block (BLOCK - 1 = 3)
        # up to max_rows - 1 = 9 without duplicating any (parent, token) edge.
        chain = [10, 11, 12, 13, 14, 15, 16, 17, 18]
        flat = tuple(20.0 + 0.5 * i for i in range(10))
        tokens, parents = flash.tree(
            win, 7, max_rows=10, round_cost=flat, chain=chain, match_len=64
        )
        self.assertEqual(tokens[0], 7)
        depths = [0]
        seen_edges = set()
        for i in range(1, len(tokens)):
            self.assertTrue(0 <= parents[i] < i)
            edge = (parents[i], tokens[i])
            self.assertNotIn(edge, seen_edges)
            seen_edges.add(edge)
            depths.append(depths[parents[i]] + 1)
        self.assertGreater(max(depths), BLOCK - 1)
        # Online observation accepts valid paths without error.
        picks = [tokens[1] if len(tokens) > 1 else 0] + [0] * (len(tokens) - 1)
        flash.observe_tree([0, 1] if len(tokens) > 1 else [0], picks)

    def test_vocab_subset_remaps_tail_tokens_and_falls_back(self):
        flash = self.load()
        # Simulate narrow subset [0..20) U [45..50) over VOCAB=50.
        flash._vocab_subsets = ((20, 45, flash.head[:20], flash.head[45:]),)
        rows = mx.array(self.rng.standard_normal((2, HIDDEN)).astype(np.float32))
        # Recent tokens inside subset: every returned id must lie in [0..20) U [45..50)
        # and its unary logit must match the full head's logit for that id.
        ids_sub, unary_sub, mass_sub = flash._score_top(rows, recent=(1, 19, 46))
        full_logits = rows @ flash.head.T
        mx.eval(ids_sub, unary_sub, mass_sub, full_logits)
        for r in range(2):
            self.assertGreater(float(mass_sub[r, 0].item()), 0.0)
            self.assertLessEqual(float(mass_sub[r, 0].item()), 1.0)
            for col in range(flash.candidates):
                tid = int(ids_sub[r, col].item())
                self.assertTrue(tid < 20 or tid >= 45)
                self.assertAlmostEqual(
                    float(unary_sub[r, col].item()),
                    float(full_logits[r, tid].item()),
                    places=4,
                )
        # Recent token outside subset (e.g. 30): falls back to full head.
        ids_fb, unary_fb, mass_fb = flash._score_top(rows, recent=(1, 30, 46))
        ids_full, unary_full, mass_full = flash._score_top(rows, recent=())
        mx.eval(ids_fb, unary_fb, mass_fb, ids_full, unary_full, mass_full)
        np.testing.assert_array_equal(np.array(ids_fb), np.array(ids_full))
        np.testing.assert_allclose(np.array(mass_fb), np.array(mass_full), atol=1e-5)

    def test_lookup_acceptance_updates_empirical_bayes_posterior(self):
        from dari_engine.engines.qwen4.dflash import _LookupAcceptance

        acc = _LookupAcceptance()
        base = acc.rate(10, 0, 2)
        acc.observe(10, [2], 1)
        acc.observe(10, [2], 1)
        # With Splash's prior weight 4.0, two accepted observations move the
        # posterior smoothly toward 1.0 without overreacting to single misses.
        self.assertAlmostEqual(acc.rate(10, 0, 2), (4.0 * base + 2.0) / 6.0, places=3)

    def test_hybrid_tree_scales_disagreeing_lookup_by_drafter_uncertainty(self):
        from dari_engine.engines.qwen4.dflash import Window

        flash = self.load()
        context = flash.context(self.features)
        win = Window(context, pos=10)
        # With an uncertain random drafter and a real match (match_len=8), the
        # lookup chain claims unassigned mass and enters the tree.
        chain = [41, 42, 43, 44, 45, 46, 47]
        cost = tuple(18.0 + 0.8 * i for i in range(10))
        tokens, _ = flash.tree(
            win, 7, max_rows=10, round_cost=cost, chain=chain, match_len=8
        )
        self.assertIn(41, tokens[1:])
        # Exact 4-agreement buckets are preserved (not collapsed to Unknown).
        self.assertIsNotNone(flash._last_lookup)
        _, _, _, _, agreements = flash._last_lookup
        self.assertIn(agreements[0], (0, 1, 2))

    def test_ring_buffer_keys_and_single_compiled_rows_match_chronological(self):
        from dari_engine.engines.qwen4.dflash import Window

        flash = self.load()
        mx.random.seed(19)
        total = flash.window + 9
        feats = mx.random.normal((total, self.features.shape[1]), dtype=mx.float32) * 0.2
        ref_ctx = flash.context(feats[-flash.window :], total - flash.window)
        ref_rows = flash.rows(ref_ctx, total, 7)

        w = flash.state()
        pos = 0
        for sz in (3, 4, flash.window - 5, 4, 3):
            w = Window(
                w.layers, pos + sz, (*w.tail, feats[pos : pos + sz]), w.cursor, w.valid
            )
            pos += sz
            ctx = flash.keys(w)
        self.assertEqual(pos, total)
        self.assertEqual(w.valid, flash.window)
        self.assertEqual(w.cursor, total - flash.window)
        got_rows = flash.rows(ctx, total, 7, valid=w.valid)
        np.testing.assert_allclose(np.array(got_rows), np.array(ref_rows), atol=5e-2)


if __name__ == "__main__":
    unittest.main()
