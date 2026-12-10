"""The Qwen4 forward computes what the official implementation computes, and a
state that commits one path of a forward continues as if the rest never ran."""

import json
import tempfile
import unittest
from pathlib import Path

import mlx.core as mx
import numpy as np

from unittest import mock

from dari_engine.engines.inkling.matrix_device import matrix_accelerator
from dari_engine.engines.qwen4 import decode, delta, experts, model as model_module
from dari_engine.engines.qwen4 import weights as weights_module
from dari_engine.engines.qwen4.decode import Decoder, pick
from dari_engine.engines.qwen4.dflash import DFlash, Window
from dari_engine.engines.qwen4.model import Head, Model
from dari_engine.engines.qwen4.weights import Packed, from_reference
from tests.qwen4_tiny import CONFIG, tokens, weights
from tests.test_qwen4_dflash import checkpoint as draft_checkpoint


def setUpModule():
    # The reference is single precision: so are these forwards, which in
    # serving read 17 rows or more in half precision.
    patch = mock.patch.object(weights_module, "WIDE", 1 << 30)
    patch.start()
    unittest.addModuleCleanup(patch.stop)

TOLERANCE = 0.05  # Logits are of order 2; one ill-conditioned row differs by 0.02.


def checkpoint():
    """The tiny checkpoint's tensors, their shapes and the reference logits."""
    reference = np.load(Path(__file__).with_name("qwen4_reference.npz"))
    shapes = json.loads(str(reference["shapes"]))
    tensors = weights(shapes)
    tensors.update({k: reference[k] for k in reference.files if k.startswith("model.")})
    return tensors, shapes, reference["logits"]


class Forward(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tensors, _, cls.logits = checkpoint()
        cls.model = Model(
            CONFIG, from_reference({k: mx.array(v) for k, v in tensors.items()})
        )
        cls.ids = tokens().tolist()

    def run_rows(self, state, ids):
        pending = self.model.forward(state, ids)
        return np.array(pending.logits), pending

    def test_chunks_match_the_reference(self):
        state, rows = self.model.state(), []
        for i in range(0, 96, 40):
            logits, pending = self.run_rows(state, self.ids[i : i + 40])
            rows.append(logits)
            state = pending.commit(range(len(pending.tokens)))
        np.testing.assert_allclose(np.concatenate(rows), self.logits, atol=TOLERANCE)

    def test_a_chain_in_spans_matches_the_reference(self):
        # A chain longer than a span is solved a span at a time, each from
        # the state the last left, and attends a block of rows at a time; a
        # chunk's first rows can still commit.
        with mock.patch.object(delta, "SPAN", 12), mock.patch.object(
            model_module, "ATTEND_BLOCK", 12
        ):
            state, rows = self.model.state(), []
            for i in range(0, 96, 40):
                logits, pending = self.run_rows(state, self.ids[i : i + 40])
                rows.append(logits)
                state = pending.commit(range(len(pending.tokens)))
            np.testing.assert_allclose(np.concatenate(rows), self.logits, atol=TOLERANCE)
            whole = self.model.forward(self.model.state(), self.ids[:40])
            state = whole.commit(range(30))
            logits, _ = self.run_rows(state, self.ids[30:60])
        np.testing.assert_allclose(logits, self.logits[30:60], atol=TOLERANCE)

    def test_a_long_chain_in_slices_matches_the_reference(self):
        # The rule takes MAX_ROWS rows at once; a longer chunk goes in slices.
        with mock.patch.object(model_module, "MAX_ROWS", 16), mock.patch.object(
            delta, "MATRIX_ROWS", 4
        ):
            state, rows = self.model.state(), []
            for i in range(0, 96, 40):
                logits, pending = self.run_rows(state, self.ids[i : i + 40])
                rows.append(logits)
                state = pending.commit(range(len(pending.tokens)))
        np.testing.assert_allclose(np.concatenate(rows), self.logits, atol=TOLERANCE)

    def test_single_rows_match_the_reference(self):
        state, _ = self.model.prefill(self.model.state(), self.ids[:50])
        for i in range(50, 96):
            logits, pending = self.run_rows(state, self.ids[i : i + 1])
            np.testing.assert_allclose(logits[0], self.logits[i], atol=TOLERANCE)
            state = pending.commit([0])

    def test_rejected_rows_leave_no_trace(self):
        state, _ = self.model.prefill(self.model.state(), self.ids[:61])
        logits, pending = self.run_rows(state, self.ids[61:64] + [7, 8, 9, 10, 11])
        np.testing.assert_allclose(logits[:3], self.logits[61:64], atol=TOLERANCE)
        logits, _ = self.run_rows(pending.commit(range(3)), self.ids[64:])
        np.testing.assert_allclose(logits, self.logits[64:], atol=TOLERANCE)

    def test_a_tree_scores_every_branch_as_its_own_chain(self):
        ids = self.ids
        state, _ = self.model.prefill(self.model.state(), ids[:61])
        # The true continuation, with wrong siblings and a wrong branch of two.
        tokens = [ids[61], 7, ids[62], 9, 8, ids[63], ids[64], 11, ids[65], ids[66]]
        parents = [-1, -1, 0, 1, 0, 2, 5, 5, 6, 8]
        path = [0, 2, 5, 6, 8, 9]
        pending = self.model.forward(state, tokens, parents)
        logits = np.array(pending.logits)
        np.testing.assert_allclose(logits[path], self.logits[61:67], atol=TOLERANCE)
        # A wrong branch scores what a chain through it scores.
        chain = self.model.forward(state, [7, 9])
        np.testing.assert_allclose(logits[[1, 3]], np.array(chain.logits), atol=1e-4)
        logits, _ = self.run_rows(pending.commit(path), ids[67:])
        np.testing.assert_allclose(logits, self.logits[67:], atol=TOLERANCE)


class Tiles(unittest.TestCase):
    def test_tiled_experts_match_the_routed_ones(self):
        rng = np.random.default_rng(0)
        count, k, inter, rows = 16, 512, 256, 50

        def packed(n, m):
            w = mx.array(rng.standard_normal((count, n, m)).astype(np.float32))
            return Packed(*mx.quantize(w, 64, 4), 4, 64)

        gate, up, down = packed(inter, k), packed(inter, k), packed(k, inter)
        x = mx.array(rng.standard_normal((rows, k)).astype(np.float32))
        index = mx.array(
            np.stack([rng.choice(count, 4, replace=False) for _ in range(rows)]).astype(
                np.uint32
            )
        )
        index = mx.concatenate([index[:30], mx.zeros((20, 4), dtype=mx.uint32) + mx.arange(4)])
        weight = mx.softmax(mx.array(rng.standard_normal((rows, 4)).astype(np.float32)))
        want = experts.routed(x, gate, up, down, index, weight)
        got = experts.tiled(x, gate, up, down, index, weight)
        scale = float(mx.abs(want).max())
        np.testing.assert_allclose(np.array(got), np.array(want), atol=1e-5 * scale)

    def test_wide_stream_write_and_mix_match_float(self):
        from dari_engine.engines.qwen4 import streams

        mx.random.seed(5)
        rows, hidden, low = 37, 256, 128
        width = 4 * hidden
        h = mx.random.normal((rows, width)).astype(mx.float32)
        x = mx.random.normal((rows, hidden)).astype(mx.float32)
        inj = mx.sigmoid(mx.random.normal((rows, 4)).astype(mx.float32))
        norm = mx.random.normal((width,)).astype(mx.float32) * 0.1
        pack = lambda n, k: Packed(
            *mx.quantize(0.05 * mx.random.normal((n, k)), group_size=64, bits=8), 8, 64
        )
        r = {
            "norm": norm,
            "down": pack(low, width),
            "inject": pack(4, width),
            "up": pack(width, low),
        }
        r["both"] = weights_module.join([r["down"], r["inject"]])[0]
        out_w, n_w = streams.written(h, x, inj, r, hidden)
        mixed_w, next_inj_w = streams.wide(
            r, out_w, hidden, model_module.squashed, model_module.injection, n_w
        )
        out_ref = model_module.write(h, x, inj)
        n_ref = model_module.rms(out_ref, norm, hidden)
        low_ref = weights_module.lin(n_ref, r["down"])
        gate_ref = mx.sigmoid(weights_module.lin(model_module.squashed(low_ref), r["up"]))
        mixed_ref = model_module.blend(gate_ref, n_ref, hidden)
        next_inj_ref = model_module.injection(weights_module.lin(n_ref, r["inject"]))
        np.testing.assert_allclose(np.array(out_w), np.array(out_ref), atol=1e-5)
        err_m = mx.sqrt(
            mx.mean((mixed_w.astype(mx.float32) - mixed_ref) ** 2)
            / mx.mean(mixed_ref**2)
        )
        err_i = mx.sqrt(
            mx.mean((next_inj_w - next_inj_ref) ** 2) / mx.mean(next_inj_ref**2)
        )
        self.assertLess(err_m.item(), 0.02)
        self.assertLess(err_i.item(), 0.02)
        # Also exercise the no-inject mixer path (HAS_INJECT=0) and norm path (n=None).
        r_no_inj = {"norm": norm, "down": r["down"], "up": r["up"]}
        out_ni, n_ni = streams.written(h, x.astype(mx.bfloat16), inj, r_no_inj, hidden)
        mixed_ni, inj_ni = streams.wide(
            r_no_inj, out_ni, hidden, model_module.squashed, model_module.injection, n_ni
        )
        self.assertIsNone(inj_ni)
        self.assertEqual(mixed_ni.shape, (rows, hidden))
        mixed_norm, inj_norm = streams.wide(
            r, out_w, hidden, model_module.squashed, model_module.injection
        )
        np.testing.assert_allclose(np.array(inj_norm), np.array(next_inj_w), atol=1e-4)

    def test_fused_delta_and_attend_gate_quantization_match_float(self):
        from dari_engine.engines.qwen4 import delta as delta_mod, int8

        mx.random.seed(9)
        rows, nh, hd = 77, 16, 128
        padded = -(-rows // int8.BM) * int8.BM
        out = mx.random.normal((1, nh, rows, hd)).astype(mx.bfloat16)
        gate = mx.random.normal((rows, nh * hd)).astype(mx.float32)
        ref = (
            out[0].transpose(1, 0, 2).reshape(rows, nh * hd).astype(mx.float32)
            * mx.sigmoid(gate)
        )
        rows_arr = mx.array([rows], dtype=mx.uint32)
        got_bf = model_module._attend_gate(
            inputs=[rows_arr, out, gate],
            template=[("NH", nh), ("HD", hd), ("WIDTH", 0), ("OUT", mx.bfloat16)],
            grid=(nh * hd, rows, 1),
            threadgroup=(hd, 1, 1),
            output_shapes=[(rows, nh * hd)],
            output_dtypes=[mx.bfloat16],
        )[0]
        np.testing.assert_allclose(
            np.array(got_bf.astype(mx.float32)), np.array(ref), rtol=2e-2, atol=2e-2
        )
        q, sc = model_module._attend_gate_i8(
            inputs=[rows_arr, out, gate],
            template=[("NH", nh), ("HD", hd), ("WIDTH", 0)],
            grid=(hd, padded, 1),
            threadgroup=(hd, 1, 1),
            output_shapes=[(padded, nh * hd), (padded,)],
            output_dtypes=[mx.int8, mx.float32],
        )
        deq = q[:rows].astype(mx.float32) * sc[:rows, None]
        err = mx.sqrt(mx.mean((deq - ref) ** 2) / mx.mean(ref**2))
        self.assertLess(err.item(), 0.02)
        self.assertEqual(float(mx.abs(q[rows:]).max()), 0.0)
        # Fused attend_read (Q, K, KH, V, VH, index_Q) + strided gate from read
        kvh, nq, id_, rope_d = 2, 4, 64, 32
        q_end = nh * 2 * hd
        k_end = q_end + kvh * hd
        v_end = k_end + kvh * hd
        w_read = v_end + (nq + 1) * id_
        raw_read = mx.random.normal((rows, w_read)).astype(mx.bfloat16)
        q_norm = mx.random.normal((hd,)).astype(mx.float32) * 0.1
        k_norm = mx.random.normal((hd,)).astype(mx.float32) * 0.1
        iq_norm = mx.random.normal((id_,)).astype(mx.float32) * 0.1
        ang = mx.random.uniform(-3.0, 3.0, (rows, rope_d // 2)).astype(mx.float32)
        cos = mx.concatenate([mx.cos(ang), mx.cos(ang)], axis=-1)
        sin = mx.concatenate([mx.sin(ang), mx.sin(ang)], axis=-1)
        q_o, k_o, kh_o, v_o, vh_o, iq_o = model_module._attend_read(
            inputs=[rows_arr, raw_read, q_norm, k_norm, iq_norm, cos, sin],
            template=[
                ("NH", nh), ("KVH", kvh), ("HD", hd), ("NQ", nq), ("ID", id_),
                ("ROPE", rope_d), ("WIDTH", w_read), ("OUT", mx.float16),
            ],
            grid=(hd * (nh + 2 * kvh + nq), rows, 1),
            threadgroup=(hd, 1, 1),
            output_shapes=[
                (1, nh, rows, hd), (1, kvh, rows, hd), (1, kvh, rows, hd),
                (1, kvh, rows, hd), (1, kvh, rows, hd), (rows, nq, id_),
            ],
            output_dtypes=[mx.float16, mx.float32, mx.float16, mx.float32, mx.float16, mx.float16],
        )
        rf = raw_read.astype(mx.float32)
        qg = rf[:, :q_end].reshape(rows, nh, 2 * hd)
        q_ref = model_module.rotate(
            model_module.rms(qg[..., :hd], q_norm), cos[:, None], sin[:, None]
        ).transpose(1, 0, 2)[None]
        k_ref = model_module.rotate(
            model_module.rms(rf[:, q_end:k_end].reshape(rows, kvh, hd), k_norm),
            cos[:, None], sin[:, None],
        ).transpose(1, 0, 2)[None]
        v_ref = rf[:, k_end:v_end].reshape(rows, kvh, hd).transpose(1, 0, 2)[None]
        iq_ref = model_module.rotate(
            model_module.rms(rf[:, v_end : v_end + nq * id_].reshape(rows, nq, id_), iq_norm),
            cos[:, None], sin[:, None],
        )
        np.testing.assert_allclose(np.array(q_o.astype(mx.float32)), np.array(q_ref), atol=5e-3)
        np.testing.assert_allclose(np.array(k_o), np.array(k_ref), atol=1e-4)
        np.testing.assert_allclose(np.array(kh_o.astype(mx.float32)), np.array(k_ref), atol=5e-3)
        np.testing.assert_allclose(np.array(v_o), np.array(v_ref), atol=1e-5)
        np.testing.assert_allclose(np.array(vh_o.astype(mx.float32)), np.array(v_ref), atol=5e-3)
        np.testing.assert_allclose(np.array(iq_o.astype(mx.float32)), np.array(iq_ref), atol=5e-3)
        # Strided gate directly from raw_read matches separate slice
        ref_strided = (
            out[0].transpose(1, 0, 2).reshape(rows, nh * hd).astype(mx.float32)
            * mx.sigmoid(qg[..., hd:].reshape(rows, nh * hd))
        )
        got_s = model_module._attend_gate(
            inputs=[rows_arr, out, raw_read],
            template=[("NH", nh), ("HD", hd), ("WIDTH", w_read), ("OUT", mx.bfloat16)],
            grid=(nh * hd, rows, 1),
            threadgroup=(hd, 1, 1),
            output_shapes=[(rows, nh * hd)],
            output_dtypes=[mx.bfloat16],
        )[0]
        np.testing.assert_allclose(
            np.array(got_s.astype(mx.float32)), np.array(ref_strided), rtol=2e-2, atol=2e-2
        )
        # DeltaNet fused RMS + sigmoid gate + int8 round
        kh, kd, vh, vd = 4, 64, 8, 64
        d_out = mx.random.normal((1, rows, vh, vd)).astype(mx.float16)
        z_off = 2 * kh * kd + vh * vd
        width = z_off + vh * vd + 2 * vh
        read = mx.random.normal((rows, width)).astype(mx.bfloat16)
        norm = mx.random.uniform(0.5, 1.5, (vd,)).astype(mx.float32)
        ref_d = delta_mod._gate[mx.bfloat16](
            inputs=[rows_arr, d_out, read, norm],
            template=[
                ("KH", kh), ("KD", kd), ("VH", vh), ("VD", vd),
                ("WIDTH", width), ("Z", z_off),
            ],
            grid=(vh * vd, rows, 1),
            threadgroup=(vd, 1, 1),
            output_shapes=[(rows, vh * vd)],
            output_dtypes=[mx.bfloat16],
        )[0].astype(mx.float32)
        threads = min(vh, 4) * vd
        qd, sd = delta_mod._gate_i8(
            inputs=[rows_arr, d_out, read, norm],
            template=[
                ("KH", kh), ("KD", kd), ("VH", vh), ("VD", vd),
                ("WIDTH", width), ("Z", z_off), ("THREADS", threads),
            ],
            grid=(threads, padded, 1),
            threadgroup=(threads, 1, 1),
            output_shapes=[(padded, vh * vd), (padded,)],
            output_dtypes=[mx.int8, mx.float32],
        )
        deq_d = qd[:rows].astype(mx.float32) * sd[:rows, None]
        err_d = mx.sqrt(mx.mean((deq_d - ref_d) ** 2) / mx.mean(ref_d**2))
        self.assertLess(err_d.item(), 0.02)
        self.assertEqual(float(mx.abs(qd[rows:]).max()), 0.0)


class Sampling(unittest.TestCase):
    def test_greedy_takes_the_likeliest(self):
        logits = mx.array([[1.0, 5.0, 2.0], [7.0, 0.0, 3.0]])
        self.assertEqual(pick(logits, 0.0).tolist(), [1, 0])

    def test_draws_follow_the_distribution_within_the_nucleus(self):
        # Probabilities .6, .3, .08, .02 over a vocabulary of 50: the first
        # two hold the nucleus of 0.95 only with the third.
        logits = np.full((1, 50), -30.0, dtype=np.float32)
        logits[0, :4] = np.log([0.6, 0.3, 0.08, 0.02])
        mx.random.seed(0)
        draws = np.array(pick(mx.array(np.repeat(logits, 8000, axis=0)), 1.0))
        counts = np.bincount(draws, minlength=50)
        self.assertEqual(counts[3:].sum(), 0)  # Mass before it already .98 > .95
        self.assertGreater(counts[2], 0)
        self.assertAlmostEqual(counts[0] / 8000, 0.6 / 0.98, delta=0.03)

    def test_sampling_with_drafts_decodes_valid_tokens(self):
        tensors, _, _ = checkpoint()
        model = Model(
            CONFIG, from_reference({k: mx.array(v) for k, v in tensors.items()})
        )
        mx.random.seed(1)
        decoder = Decoder(model)
        decoder.start(tokens().tolist()[:20], 0.8)
        out = list(decoder.tokens(10, 0.8))
        self.assertEqual(len(out), 10)
        self.assertTrue(all(0 <= t < CONFIG["vocab_size"] for t in out))


    def test_routes_in_kernels_match_the_separate_operations(self):
        rng = np.random.default_rng(2)
        count, k, inter, rows, top = 32, 512, 256, 5, 4

        def packed(*shape, scale_dtype=mx.float32):
            w = mx.array(rng.standard_normal(shape).astype(np.float32))
            wq, sc, bi = mx.quantize(w, 64, 4)
            return Packed(wq, sc.astype(scale_dtype), bi.astype(scale_dtype), 4, 64)

        gate, up = packed(count, inter, k, scale_dtype=mx.bfloat16), packed(count, inter, k, scale_dtype=mx.bfloat16)
        down = packed(count, k, inter, scale_dtype=mx.bfloat16)
        own, own_down = packed(2 * inter, k), packed(k, inter)
        router = mx.array(rng.standard_normal((count + 1, k)).astype(np.float32))
        x = mx.array(rng.standard_normal((rows, k)).astype(np.float32))

        index, weight = experts.route(x, router, top)
        scores = x @ router.T
        best = np.argsort(-np.array(scores[:, :count]), axis=1)[:, :top]
        np.testing.assert_array_equal(np.array(index)[:, :top], best)
        self.assertTrue((np.array(index)[:, top] == count).all())
        chosen = mx.take_along_axis(scores[:, :count], mx.array(best), axis=1)
        want = mx.concatenate(
            [mx.softmax(chosen, axis=1), mx.sigmoid(scores[:, count:])], axis=1
        )
        np.testing.assert_allclose(np.array(weight), np.array(want), atol=1e-5)

        got = experts.routed(x, gate, up, down, index, weight, own, own_down)
        routes = experts.routed(
            x, gate, up, down, index[:, :top], weight[:, :top]
        )
        gu = mx.quantized_matmul(x, own.weight, own.scales, own.biases, True, 64, 4)
        y = gu[:, :inter] * mx.sigmoid(gu[:, :inter]) * gu[:, inter:]
        shared = mx.quantized_matmul(
            y, own_down.weight, own_down.scales, own_down.biases, True, 64, 4
        )
        want = routes + weight[:, top:] * shared
        scale = float(mx.abs(want).max())
        np.testing.assert_allclose(np.array(got), np.array(want), atol=1e-5 * scale)

        for r_count in (1, rows, 10):
            xr = mx.array(rng.standard_normal((r_count, k)).astype(np.float32))
            ir, wr = experts.route(xr, router, top)
            ref = experts.routed(xr, gate, up, down, ir, wr, own, own_down)
            ref_scale = float(mx.abs(ref).max())
            out = experts.fused_moe(xr, router, gate, up, down, own, own_down, top)
            np.testing.assert_allclose(
                np.array(out), np.array(ref), atol=1e-5 * ref_scale
            )

    def test_sorted_bf16_experts_stay_close_to_the_routed_ones(self):
        rng = np.random.default_rng(1)
        count, k, inter, rows = 16, 512, 256, 40

        def packed(n, m):
            w = mx.array(rng.standard_normal((count, n, m)).astype(np.float32))
            return Packed(*mx.quantize(w, 64, 4), 4, 64)

        gate, up, down = packed(inter, k), packed(inter, k), packed(k, inter)
        x = mx.array(rng.standard_normal((rows, k)).astype(np.float32))
        index = mx.array(
            np.stack([rng.choice(count, 4, replace=False) for _ in range(rows)]).astype(
                np.uint32
            )
        )
        weight = mx.softmax(mx.array(rng.standard_normal((rows, 4)).astype(np.float32)))
        want = experts.routed(x, gate, up, down, index, weight)
        got = experts.grouped(x, gate, up, down, index, weight, mx.bfloat16)
        scale = float(mx.abs(want).max())
        np.testing.assert_allclose(
            np.array(got.astype(mx.float32)), np.array(want), atol=2e-2 * scale
        )
        # Joined gate_up with fused shared expert matches separate routed + shared.
        gate_up = experts.join_experts(gate, up)
        shared = mx.array(rng.standard_normal((rows, k)).astype(np.float32)).astype(
            mx.bfloat16
        )
        shared_w = mx.sigmoid(
            mx.array(rng.standard_normal((rows, 1)).astype(np.float32))
        )
        np.testing.assert_allclose(
            np.array(experts.routed(x, gate_up, None, down, index, weight)),
            np.array(want),
            atol=1e-5 * scale,
        )
        np.testing.assert_allclose(
            np.array(experts.tiled(x, gate_up, None, down, index, weight)),
            np.array(want),
            atol=1e-5 * scale,
        )
        got_j = experts.grouped(
            x, gate_up, None, down, index, weight, mx.bfloat16, shared, shared_w
        )
        want_j = want + shared_w * shared.astype(mx.float32)
        np.testing.assert_allclose(
            np.array(got_j.astype(mx.float32)),
            np.array(want_j),
            atol=2e-2 * float(mx.abs(want_j).max()),
        )

    def test_flash_attention_matches_indexed_attention(self):
        rng = np.random.default_rng(7)
        nh, kvh, hd, group, budget = 16, 2, 256, 4, 8
        dummy = Model.__new__(Model)
        dummy.config = {
            "num_attention_heads": nh,
            "num_key_value_heads": kvh,
            "head_dim": hd,
            "indexer_compress_ratio": group,
        }
        # Test both dense (count <= budget) and sparse (count > budget, with closing blocks & tree)
        # across both float32 and float16 KV storage.
        for T, R, parents, kv_dtype in (
            (19, 6, [-1, 0, 1, 2, 3, 4], mx.float32),  # dense chain
            (19, 6, [-1, 0, 0, 1, 2, 3], mx.float16),  # dense tree (f16 KV)
            (62, 8, [-1, 0, 1, 2, 3, 4, 5, 6], mx.float32),  # sparse chain with closing blocks
            (62, 8, [-1, 0, 0, 1, 2, 3, 4, 5], mx.float16),  # sparse tree (f16 KV)
        ):
            done, open_ = divmod(T, group)
            rows = model_module.Rows(parents)
            positions = T + rows.depth
            q = mx.array(rng.standard_normal((R, nh, hd)).astype(np.float32) * 0.2)
            keys = mx.array(rng.standard_normal((1, kvh, T + R + 8, hd)).astype(np.float32) * 0.2).astype(kv_dtype)
            values = mx.array(rng.standard_normal((1, kvh, T + R + 8, hd)).astype(np.float32) * 0.2).astype(kv_dtype)
            gate = mx.array(rng.standard_normal((R, nh * hd)).astype(np.float32) * 0.5)
            closing = np.nonzero((positions + 1) % group == 0)[0]
            count = done + len(closing)
            dims = [count, budget, done, open_, len(closing), R]
            dims_arr = mx.array(dims, dtype=mx.uint32)
            if count <= budget:
                want = dummy._attend(q, keys, values, rows.seen(T)) * mx.sigmoid(gate)
                all_mask = (1 << R) - 1
                col_mask = (
                    rows.within.T.astype(np.uint32) @ (1 << np.arange(R, dtype=np.uint32))
                )
                near_mask = np.concatenate(
                    [np.full(open_, all_mask, dtype=np.uint32), col_mask]
                )
                dummy_u32 = mx.zeros((1,), dtype=mx.uint32)
                got = dummy._flash(
                    q, keys, values, gate, dims_arr, done,
                    dummy_u32, dummy_u32,
                    dummy_u32, mx.array(near_mask), dense=1,
                )
            else:
                members = np.stack([rows.back(d, open_)[closing] for d in range(group)], 1)
                first_open = ((positions + 1) // group * group)[:, None]
                near = np.zeros((R, open_ + R), dtype=bool)
                near[:, :open_] = done * group + np.arange(open_)[None, :] >= first_open
                near[:, open_:] = rows.within & (positions[None, :] >= first_open)
                scores = mx.array(np.maximum(rng.standard_normal((R, count)).astype(np.float32), 0.0))
                fresh = np.zeros((R, max(len(closing), 1)), dtype=bool)
                fresh[:, : len(closing)] = rows.within[:, closing]
                spans = np.zeros((max(len(closing), 1), open_ + R), dtype=bool)
                np.put_along_axis(spans[: len(closing)], members, True, axis=1)
                index = model_module._pick(
                    inputs=[dims_arr, scores, mx.array(fresh), mx.array(near), mx.array(spans)],
                    template=[("GROUP", group), ("THREADS", model_module.CHOOSERS)],
                    grid=(model_module.CHOOSERS, R, 1),
                    threadgroup=(model_module.CHOOSERS, 1, 1),
                    output_shapes=[(R, budget * group + open_ + R)],
                    output_dtypes=[mx.uint32],
                )[0]
                want = dummy._attend(q, keys, values, index) * mx.sigmoid(gate)
                row_blk, row_near = model_module._pick_mark(
                    inputs=[dims_arr, scores, mx.array(fresh), mx.array(near), mx.array(spans)],
                    template=[("THREADS", model_module.CHOOSERS)],
                    grid=(model_module.CHOOSERS, R, 1),
                    threadgroup=(model_module.CHOOSERS, 1, 1),
                    output_shapes=[(R, max(done, 1)), (R, open_ + R)],
                    output_dtypes=[mx.uint8, mx.uint8],
                )
                cap = max(1, min(done, R * budget))
                blk_id, blk_mask, num_blks, near_mask = model_module._pack_union(
                    inputs=[dims_arr, row_blk, row_near],
                    template=[("R", R)],
                    grid=(model_module.CHOOSERS, 1, 1),
                    threadgroup=(model_module.CHOOSERS, 1, 1),
                    output_shapes=[(cap,), (cap,), (1,), (open_ + R,)],
                    output_dtypes=[mx.uint32] * 4,
                )
                got = dummy._flash(
                    q, keys, values, gate, dims_arr, done,
                    blk_id, blk_mask, num_blks, near_mask, dense=0,
                )
            np.testing.assert_allclose(np.array(got), np.array(want), atol=1e-5)

    def test_fused_tiled_mix_and_attend_prep_match_reference(self):
        from dari_engine.engines.qwen4 import streams as streams_mod

        rng = np.random.default_rng(11)
        H, S, LOW = 256, 4, 256
        W = H * S

        def p(r, c):
            w = mx.array(rng.standard_normal((r, c)).astype(np.float32) * 0.1)
            wq, sc, bi = mx.quantize(w, 64, 8)
            return Packed(wq, sc.astype(mx.float32), bi.astype(mx.float32), 8, 64)

        r_full = {
            "norm": mx.array(rng.standard_normal((W,)).astype(np.float32) * 0.1),
            "down": p(LOW, W),
            "up": p(W, LOW),
            "inject": p(S, W),
        }
        r_final = {"norm": r_full["norm"], "down": r_full["down"], "up": r_full["up"]}
        for rows in (2, 8, 12):
            h = mx.array(rng.standard_normal((rows, W)).astype(np.float32) * 0.3)
            x = mx.array(rng.standard_normal((rows, H)).astype(np.float32) * 0.3)
            inj = mx.array(rng.standard_normal((rows, S)).astype(np.float32) * 0.3)
            h_ref = model_module.write(h, x, inj)
            n_ref = model_module.rms(h_ref, r_full["norm"], H)
            h_got, n_got = streams_mod.written(h, x, inj, r_full, H, mx.float32)
            np.testing.assert_allclose(np.array(h_got), np.array(h_ref), atol=1e-5)
            np.testing.assert_allclose(np.array(n_got), np.array(n_ref), atol=1e-5)

            m_ref, t_ref = streams_mod.mix(r_full, h_ref, H)
            m_got, t_got = streams_mod.tiled_mix(r_full, h_ref, H, n_got)
            np.testing.assert_allclose(np.array(m_got), np.array(m_ref), atol=1e-4)
            np.testing.assert_allclose(np.array(t_got), np.array(t_ref), atol=1e-4)

            # Final mixer (no inject) and n=None path (exact FP32 reference)
            def exact_qmm(a, p):
                return mx.quantized_matmul(
                    a, p.weight, p.scales, p.biases, True, p.group, p.bits
                )

            gate_ref = mx.sigmoid(
                exact_qmm(
                    model_module.squashed(exact_qmm(n_ref, r_final["down"])),
                    r_final["up"],
                )
            )
            mf_ref = model_module.blend(gate_ref, n_ref, H)
            mf_got, tf_got = streams_mod.tiled_mix(r_final, h_ref, H)
            self.assertIsNone(tf_got)
            np.testing.assert_allclose(np.array(mf_got), np.array(mf_ref), atol=1e-4)
            # Also verify bfloat16 I/O paths (X_BF16 in mix_write_f32 and OUT=bf16 in tiled_mix)
            h_bf, n_bf = streams_mod.written(h, x.astype(mx.bfloat16), inj, r_full, H, mx.float32)
            h_bf_ref = model_module.write(h, x.astype(mx.bfloat16).astype(mx.float32), inj)
            np.testing.assert_allclose(np.array(h_bf), np.array(h_bf_ref), atol=1e-5)
            m_bf, _ = streams_mod.tiled_mix(r_full, h_ref, H, n_got, out_dtype=mx.bfloat16)
            self.assertEqual(m_bf.dtype, mx.bfloat16)
            np.testing.assert_allclose(
                np.array(m_bf.astype(mx.float32)),
                np.array(m_got.astype(mx.bfloat16).astype(mx.float32)),
                atol=1e-4,
            )

        # Test attend_prep against separate rms + rotate + transpose
        nh, kvh, hd, nq, id_, rot = 16, 2, 256, 4, 128, 64
        q_end, k_end, v_end = nh * 2 * hd, nh * 2 * hd + kvh * hd, nh * 2 * hd + 2 * kvh * hd
        total = v_end + (nq + 1) * id_
        for rows in (1, 8):
            read = mx.array(rng.standard_normal((rows, total)).astype(np.float32) * 0.2)
            ang = rng.standard_normal((rows, rot // 2)).astype(np.float32)
            cos = mx.array(np.concatenate([np.cos(ang)] * 2, -1))
            sin = mx.array(np.concatenate([np.sin(ang)] * 2, -1))
            qn = mx.array(rng.standard_normal((hd,)).astype(np.float32) * 0.1)
            kn = mx.array(rng.standard_normal((hd,)).astype(np.float32) * 0.1)
            iqn = mx.array(rng.standard_normal((id_,)).astype(np.float32) * 0.1)
            qg = read[:, :q_end].reshape(rows, nh, 2 * hd)
            q_ref = model_module.rotate(model_module.rms(qg[..., :hd], qn), cos[:, None], sin[:, None])
            g_ref = qg[..., hd:].reshape(rows, nh * hd)
            k_ref = model_module.rotate(
                model_module.rms(read[:, q_end:k_end].reshape(rows, kvh, hd), kn),
                cos[:, None], sin[:, None],
            ).transpose(1, 0, 2)[None]
            v_ref = read[:, k_end:v_end].reshape(rows, kvh, hd).transpose(1, 0, 2)[None]
            iq_ref = model_module.rotate(
                model_module.rms(read[:, v_end : v_end + nq * id_].reshape(rows, nq, id_), iqn),
                cos[:, None], sin[:, None],
            )
            q_g, g_g, k_g, v_g, iq_g = model_module._attend_prep(
                inputs=[read, cos, sin, qn, kn, iqn],
                template=[("NH", nh), ("KVH", kvh), ("HD", hd), ("NQ", nq), ("ID", id_), ("ROT", rot), ("R", rows)],
                grid=(hd * (nh + kvh + nq), rows, 1),
                threadgroup=(hd, 1, 1),
                output_shapes=[(rows, nh, hd), (rows, nh * hd), (1, kvh, rows, hd), (1, kvh, rows, hd), (rows, nq, id_)],
                output_dtypes=[mx.float32] * 5,
            )
            for got_a, ref_a in ((q_g, q_ref), (g_g, g_ref), (k_g, k_ref), (v_g, v_ref), (iq_g, iq_ref)):
                np.testing.assert_allclose(np.array(got_a), np.array(ref_a), atol=1e-5)

        # Test 1-pass 8x8/8x16 affine_tiled across 4-bit and 8-bit weights
        for bits in (4, 8):
            k_dim, n_dim = 512, 256
            w_f = mx.array(rng.standard_normal((n_dim, k_dim)).astype(np.float32) * 0.1)
            wq, sc, bi = mx.quantize(w_f, 64, bits)
            pw = Packed(wq, sc.astype(mx.float32), bi.astype(mx.float32), bits, 64)
            for rows in (6, 8, 12, 16):
                xr = mx.array(rng.standard_normal((rows, k_dim)).astype(np.float32) * 0.2)
                want = mx.quantized_matmul(xr, pw.weight, pw.scales, pw.biases, True, 64, bits)
                got = weights_module.tiled(xr, pw)
                np.testing.assert_allclose(np.array(got), np.array(want), atol=1e-4)


class DraftHead(unittest.TestCase):
    """No official forward exists for the head, so these check only that its
    state carries what a single forward over the same rows computes, and that
    verifying its drafts never changes the tokens."""

    @classmethod
    def setUpClass(cls):
        tensors, shapes, _ = checkpoint()
        hidden = CONFIG["hidden_size"]
        head = {
            "mtp.fc_hidden.weight": (hidden, hidden),
            "mtp.fc_embedding.weight": (hidden, hidden),
            "mtp.pre_fc_norm_hidden.weight": (4 * hidden,),
            "mtp.pre_fc_norm_embedding.weight": (hidden,),
        }
        for name, shape in shapes.items():
            # The head's layer has the shape of a sparse-attention layer.
            if name.startswith(("model.layers.3.", "model.hyper_connection_mixer.")):
                head[
                    "mtp." + name.removeprefix("model.").replace("layers.3", "layers.0")
                ] = shape
        tensors.update(weights(head))
        tensors = from_reference({k: mx.array(v) for k, v in tensors.items()})
        cls.model = Model(CONFIG, tensors)
        cls.draft = Head(cls.model, tensors)

    def test_verified_drafts_decode_the_same_tokens(self):
        prompt = tokens().tolist()[:30]
        plain = Decoder(self.model)
        plain.start(prompt)
        expected = list(plain.tokens(24))

        class Right:
            """Drafts what the model will say, then one wrong token."""

            state = self.draft.state
            forward = self.draft.forward

            def draft(head, state, streams, token, count, *gates):
                at = state.pos + 1 - len(prompt) + 1
                return [*expected[at : at + count - 1], 0][:count]

        for head, drafts in ((self.draft, 3), (Right(), 4)):
            decoder = Decoder(self.model, head, drafts)
            decoder.start(prompt)
            self.assertEqual(list(decoder.tokens(24)), expected)
        self.assertGreater(decoder.kept, 12)

    def test_the_head_drafts_while_it_is_sure(self):
        prompt = tokens().tolist()[:30]
        decoder = Decoder(self.model, self.draft, 3)
        decoder.start(prompt)
        heading, streams, token = decoder.drafting[0], decoder.streams, decoder.token
        every = self.draft.draft(heading, streams, token, 3)
        self.assertEqual(len(every), 3)
        # Never sure enough to keep a draft; sure enough for one, not for more.
        self.assertEqual(self.draft.draft(heading, streams, token, 3, sure=1.1), [])
        self.assertEqual(self.draft.draft(heading, streams, token, 3, more=1.1), every[:1])
        self.assertEqual(self.draft.draft(heading, streams, token, 3, 1e-9, 1e-9), every)

    def test_a_draft_models_blocks_decode_the_same_tokens(self):
        prompt = tokens().tolist()[:30]
        plain = Decoder(self.model)
        plain.start(prompt)
        expected = list(plain.tokens(24))

        class Right:
            """A draft model that drafts what the model will say, then one
            wrong token, and is sure of every one."""

            block, layer_ids = 8, (0,)

            def state(flash):
                return Window()

            def read(flash, window, taps, count=None):
                return Window(pos=window.pos + taps[0][:count].shape[0])

            def keys(flash, window):
                return window.layers

            def draft(flash, window, token, depth):
                at = window.pos - len(prompt) + 1
                return [*expected[at : at + depth - 1], 0][:depth], [1.0] * depth

        for drafts in ({}, {"head": self.draft, "drafts": 3}):
            decoder = Decoder(self.model, flash=Right(), **drafts)
            decoder.start(prompt)
            self.assertEqual(list(decoder.tokens(24)), expected)
            self.assertGreater(decoder.kept, 8)

    def test_a_client_that_stops_inside_a_round_keeps_its_cache(self):
        prompt = tokens().tolist()[:30]
        plain = Decoder(self.model)
        plain.start(prompt)
        expected = list(plain.tokens(24))

        class Right:
            """Drafts seven of the model's own tokens a round."""

            block, layer_ids = 8, (0,)

            def state(flash):
                return Window()

            def read(flash, window, taps, count=None):
                return Window(pos=window.pos + taps[0][:count].shape[0])

            def keys(flash, window):
                return window.layers

            def draft(flash, window, token, depth):
                at = window.pos - len(prompt) + 1
                return expected[at : at + depth], [1.0] * depth

        for drafts in ({}, {"head": self.draft, "drafts": 3}):
            decoder = Decoder(self.model, flash=Right(), **drafts)
            decoder.start(prompt)
            answer = decoder.tokens(24)
            taken = [next(answer) for _ in range(5)]  # Three into a round of eight.
            answer.close()
            self.assertEqual(taken, expected[:5])
            # The next turn has what the client took, and something new.
            decoder.start(prompt + taken + [7, 8, 9])
            self.assertEqual(decoder.reused, len(prompt) + 5)
            again = Decoder(self.model)
            again.start(prompt + taken + [7, 8, 9])
            self.assertEqual(list(decoder.tokens(6)), list(again.tokens(6)))

    def test_a_draft_model_follows_the_models_streams(self):
        prompt = tokens().tolist()[:30]
        plain = Decoder(self.model)
        plain.start(prompt)
        expected = list(plain.tokens(24))
        with tempfile.TemporaryDirectory() as d:
            draft_checkpoint(
                d,
                np.random.default_rng(0),
                hidden=CONFIG["hidden_size"],
                vocab=CONFIG["vocab_size"],
            )
            flash = DFlash(d, self.model)
        # A random draft is sure of nothing: verify what it drafts anyway.
        with mock.patch.object(Decoder, "SURE", 0.0):
            decoder = Decoder(self.model, flash=flash)
            decoder.start(prompt)
            self.assertEqual(list(decoder.tokens(24)), expected)
        self.assertGreater(decoder.drafted, 24)
        # It attends to its last positions only, however long the text.
        window = decoder.drafting[1]
        self.assertEqual(window.pos, decoder.state.pos)
        self.assertEqual(flash.keys(window)[0][0].shape[2], flash.window)

    def test_head_catchup_batches_via_kv_read(self):
        prompt = tokens().tolist()[:24]
        plain = Decoder(self.model)
        plain.start(prompt)
        expected = list(plain.tokens(18))

        with tempfile.TemporaryDirectory() as d:
            draft_checkpoint(
                d,
                np.random.default_rng(0),
                hidden=CONFIG["hidden_size"],
                vocab=CONFIG["vocab_size"],
            )
            flash = DFlash(d, self.model)

        read_calls = []
        orig_read = self.draft.read

        def spy_read(state, streams, toks):
            read_calls.append(len(toks))
            return orig_read(state, streams, toks)

        with (
            mock.patch.object(Decoder, "SURE", 0.0),
            mock.patch.object(self.draft, "read", side_effect=spy_read),
        ):
            decoder = Decoder(self.model, self.draft, 2, flash=flash)
            decoder.start(prompt)
            # Prefill used one KV-only read; decode starts on flash, then probes head.
            self.assertEqual(len(read_calls), 1)
            got = list(decoder.tokens(18))
            self.assertEqual(got, expected)
            # Switching from flash to head batched the queued flash rounds into one read.
            self.assertTrue(any(n >= 2 for n in read_calls[1:]))
            # Next turn flushes any remaining queued rounds with the new prompt tokens.
            turn2 = prompt + got + [3, 4, 5]
            decoder.start(turn2)
            self.assertEqual(decoder.reused, len(prompt) + len(got))
            again = Decoder(self.model, self.draft, 2)
            again.start(turn2)
            self.assertEqual(list(decoder.tokens(8)), list(again.tokens(8)))

    def test_the_draft_ahead_drafts_and_the_other_gets_its_turns(self):
        # When DFlash yields >= FLASH_ENOUGH tokens/round, it stays on flash
        # without wasting rounds probing the 3-token head.
        fast = Decoder(self.model, self.draft, 2, flash=object())
        used_fast = []
        for _ in range(25):
            name = fast._draft()
            used_fast.append(name)
            fast._yielded(name, 5, 0.04)
        self.assertEqual(used_fast, ["flash"] * 25)

        # When DFlash drops below FLASH_ENOUGH, both drafts get two rounds,
        # the faster one runs, and the slower one gets periodic probes with backoff.
        decoder = Decoder(self.model, self.draft, 2, flash=object())
        used = []
        for _ in range(56):
            name = decoder._draft()
            used.append(name)
            # Flash yields 2.2 tokens in 30 ms (73 tok/s), head 1.5 in 30 ms (50 tok/s).
            decoder._yielded(name, *((2.2, 0.03) if name == "flash" else (1.5, 0.03)))
        self.assertEqual(used[:4], ["flash", "flash", "head", "head"])
        self.assertEqual(used[4:20], ["flash"] * 16)
        self.assertEqual(used[20:22], ["head"] * 2)
        # The head came back well behind: it waits twice as long for its next.
        self.assertEqual(used[22:54], ["flash"] * 32)
        self.assertEqual(used[54:56], ["head"] * 2)

    def test_a_continued_prompt_reads_only_the_new_tokens(self):
        ids = tokens().tolist()
        decoder = Decoder(self.model, self.draft, 2)
        decoder.start(ids[:30])
        first = list(decoder.tokens(10))
        read = decoder.ids
        turn = read + ids[40:52]
        decoder.start(turn)
        self.assertEqual(decoder.reused, len(read))
        after = list(decoder.tokens(12))
        fresh = Decoder(self.model, self.draft, 2)
        fresh.start(turn)
        self.assertEqual(after, list(fresh.tokens(12)))

    def test_a_prompt_that_rereads_the_answer_resumes_from_the_last_prompt(self):
        ids = tokens().tolist()
        decoder = Decoder(self.model, self.draft, 2)
        decoder.start(ids[:30])
        list(decoder.tokens(10))
        turn = ids[:30] + [5, 6, 7] + ids[40:50]  # The answer reads differently.
        decoder.start(turn)
        self.assertEqual(decoder.reused, 30)
        after = list(decoder.tokens(10))
        fresh = Decoder(self.model, self.draft, 2)
        fresh.start(turn)
        self.assertEqual(after, list(fresh.tokens(10)))

    def test_another_conversation_resumes_after_the_shared_opening(self):
        ids = tokens().tolist()
        opening, first, second = ids[:24], ids[24:40], ids[50:70]
        with mock.patch.object(decode, "OPENING", 8):
            decoder = Decoder(self.model, self.draft, 2)
            decoder.start(opening + first, opening=24)
            list(decoder.tokens(6))
            for turn in (second, first, second):
                decoder.start(opening + turn, opening=24)
                self.assertEqual(decoder.reused, 24)
                after = list(decoder.tokens(8))
                fresh = Decoder(self.model, self.draft, 2)
                fresh.start(opening + turn)
                self.assertEqual(after, list(fresh.tokens(8)))
            # A request with another opening does not push this one out.
            decoder.start(ids[70:90] + first, opening=20)
            decoder.start(opening + ids[40:50], opening=24)
            self.assertEqual(decoder.reused, 24)
            decoder.start(ids[70:90] + second, opening=20)
            self.assertEqual(decoder.reused, 20)

    def test_a_conversation_resumes_where_it_stood_after_another_one(self):
        ids = tokens().tolist()
        main = Decoder(self.model, self.draft, 2)
        main.start(ids[:30])
        said = list(main.tokens(6))
        main.start(ids[60:80])  # Another conversation takes a turn.
        list(main.tokens(4))
        turn = ids[:30] + said + ids[40:50]
        main.start(turn)
        self.assertEqual(main.reused, 36)
        after = list(main.tokens(8))
        fresh = Decoder(self.model, self.draft, 2)
        fresh.start(turn)
        self.assertEqual(after, list(fresh.tokens(8)))
        with mock.patch.object(decode, "OTHERS", 2):
            main.start(ids[60:80] + ids[:5])  # Two others take turns, then back,
            list(main.tokens(4))
            main.start(ids[80:95])
            list(main.tokens(4))
            main.start(turn + [7, 8, 9] + ids[50:56])  # its answer read differently.
        self.assertEqual(main.reused, len(turn))

    def test_committed_rows_continue_like_one_forward(self):
        model, draft = self.model, self.draft
        ids = tokens().tolist()[:40]
        streams = model.forward(model.state(), ids).streams

        whole = np.array(draft.forward(draft.state(), streams[:-1], ids[1:]).logits)
        state, rows = draft.state(), []
        for i in range(39):
            pending = draft.forward(state, streams[i : i + 1], ids[i + 1 : i + 2])
            rows.append(np.array(pending.logits)[0])
            state = pending.commit([0])
        np.testing.assert_allclose(np.stack(rows), whole, atol=1e-3)
        drafted = draft.draft(state, streams[-1:], 5, 4)
        self.assertEqual(len(drafted), 4)
        self.assertEqual(state.pos, 39)
        # Head.read advances the cache identically across arbitrary chunk splits.
        ref = draft.forward(draft.state(), streams[:-1], ids[1:]).commit(range(39))
        fast = draft.state()
        for a, b in ((0, 11), (11, 26), (26, 39)):
            fast = draft.read(fast, streams[a:b], ids[a + 1 : b + 1])
        self.assertEqual(fast.pos, ref.pos)
        for key in ("k", "v", "groups"):
            np.testing.assert_allclose(
                np.array(fast.layers[0]["store"][key]),
                np.array(ref.layers[0]["store"][key]),
                atol=1e-4,
            )
        np.testing.assert_allclose(
            np.array(fast.layers[0]["tail"]),
            np.array(ref.layers[0]["tail"]),
            atol=1e-4,
        )


@unittest.skipUnless(
    mx.metal.is_available() and matrix_accelerator(), "requires matrix accelerator"
)
class Int8Products(unittest.TestCase):
    def test_a_chunk_product_in_integers_is_the_product(self):
        from dari_engine.engines.qwen4 import int8

        mx.random.seed(3)
        for bits, rows, n in ((4, 1024, 260), (8, 77, 192)):
            with self.subTest(bits=bits, rows=rows):
                full = 0.05 * mx.random.normal((n, 512))
                w = Packed(*mx.quantize(full, group_size=64, bits=bits), bits, 64)
                x = mx.random.normal((rows, 512)).astype(mx.bfloat16)
                exact = x.astype(mx.float32) @ w.rows(mx.arange(n)).T
                got = int8.product(x, w, mx.bfloat16).astype(mx.float32)
                self.assertEqual(got.shape, (rows, n))
                error = mx.sqrt(mx.mean((got - exact) ** 2) / mx.mean(exact**2))
                self.assertLess(error.item(), 0.03)

    def test_wide_stream_write_and_mix_in_integers_match_float(self):
        from dari_engine.engines.qwen4 import int8, streams

        mx.random.seed(4)
        rows, hidden, low = 77, 256, 128
        width = 4 * hidden
        h = mx.random.normal((rows, width)).astype(mx.float32)
        x = mx.random.normal((rows, hidden)).astype(mx.float32)
        inj = mx.sigmoid(mx.random.normal((rows, 4)).astype(mx.float32))
        norm = mx.random.normal((width,)).astype(mx.float32) * 0.1
        pack = lambda n, k: Packed(
            *mx.quantize(0.05 * mx.random.normal((n, k)), group_size=64, bits=8), 8, 64
        )
        r = {
            "norm": norm,
            "down": pack(low, width),
            "inject": pack(4, width),
            "up": pack(width, low),
        }
        int8.prepare(r)
        for x_in in (x, x.astype(mx.bfloat16)):
            out_i8, n_i8 = streams.written(h, x_in, inj, r, hidden)
            mixed_i8, next_inj_i8 = streams.wide(
                r, out_i8, hidden, model_module.squashed, model_module.injection, n_i8
            )
            mixed_norm, next_inj_norm = streams.wide(
                r, out_i8, hidden, model_module.squashed, model_module.injection
            )
            out_ref = model_module.write(h, x_in.astype(mx.float32), inj)
            n_ref = model_module.rms(out_ref, norm, hidden)
            low_ref = weights_module.lin(n_ref, r["down"])
            gate_ref = mx.sigmoid(
                weights_module.lin(model_module.squashed(low_ref), r["up"])
            )
            mixed_ref = model_module.blend(gate_ref, n_ref, hidden)
            next_inj_ref = model_module.injection(weights_module.lin(n_ref, r["inject"]))
            np.testing.assert_allclose(np.array(out_i8), np.array(out_ref), atol=1e-5)
            for got_m, got_i in ((mixed_i8, next_inj_i8), (mixed_norm, next_inj_norm)):
                err_m = mx.sqrt(
                    mx.mean((got_m.astype(mx.float32) - mixed_ref) ** 2)
                    / mx.mean(mixed_ref**2)
                )
                err_i = mx.sqrt(
                    mx.mean((got_i - next_inj_ref) ** 2) / mx.mean(next_inj_ref**2)
                )
                self.assertLess(err_m.item(), 0.04)
                self.assertLess(err_i.item(), 0.04)
        # Final mixer without inject.
        r_no_inj = {"norm": norm, "down": r["down"], "up": r["up"]}
        out_ni, n_ni = streams.written(h, x.astype(mx.bfloat16), inj, r_no_inj, hidden)
        mixed_ni, inj_ni = streams.wide(
            r_no_inj, out_ni, hidden, model_module.squashed, model_module.injection, n_ni
        )
        self.assertIsNone(inj_ni)
        self.assertEqual(mixed_ni.shape, (rows, hidden))


@unittest.skipUnless(mx.metal.is_available(), "requires Metal")
class DecodeKernels(unittest.TestCase):
    def test_delta_few_mma_matches_scalar_on_chains_and_trees(self):
        from dari_engine.engines.qwen4 import delta

        mx.random.seed(11)
        kh, kd, vh, vd, taps = 2, 128, 4, 128, 4
        c = 2 * kh * kd + vh * vd
        width = c + vh * vd + 2 * vh
        S = mx.random.normal((vh, kd, vd), dtype=mx.float32) * 0.05
        kept = mx.random.normal((taps - 1, c), dtype=mx.float32) * 0.1
        conv = mx.random.normal((c, taps), dtype=mx.float32) * 0.1
        dt = mx.random.normal((vh,), dtype=mx.float32) * 0.1
        rate = -mx.abs(mx.random.normal((vh,), dtype=mx.float32)) * 0.1
        norm = mx.random.normal((vd,), dtype=mx.float32) * 0.1
        for parents in (
            [-1, 0, 1],
            [-1, 0, 0, 1, 1, 2, 3, 4],
            [-1, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10],
            [-1, 0, 0, 1, 2, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12],
        ):
            r = len(parents)
            rows = model_module.Rows(parents)
            read = mx.random.normal((r, width), dtype=mx.float32) * 0.1
            back = rows.delta_back(taps, taps - 1)
            within = rows.within_f32()
            tpl = [("KH", kh), ("KD", kd), ("VH", vh), ("VD", vd), ("R", r), ("TAPS", taps)]
            shapes = [(r, vh * vd), (r, vh, kd), (r, vh, vd), (r, vh)]
            dtypes = [mx.float32] * 4
            ref = delta._few(
                inputs=[S, kept, read, back, conv, within, dt, rate, norm],
                template=tpl,
                grid=(vd * vh, 1, 1),
                threadgroup=(vd, 1, 1),
                output_shapes=shapes,
                output_dtypes=dtypes,
            )
            got = delta._few_mma(
                inputs=[S, kept, read, back, conv, within, dt, rate, norm],
                template=tpl,
                grid=(vd * vh, 1, 1),
                threadgroup=(vd, 1, 1),
                output_shapes=shapes,
                output_dtypes=dtypes,
            )
            for a, b in zip(ref, got):
                np.testing.assert_allclose(np.array(b), np.array(a), atol=1e-5)

    def test_half_qmm_matches_float_lin(self):
        mx.random.seed(13)
        for bits in (4, 8):
            full = 0.05 * mx.random.normal((1024, 256))
            w = Packed(*mx.quantize(full, group_size=64, bits=bits), bits, 64)
            x = mx.random.normal((8, 256))
            ref = mx.quantized_matmul(x, w.weight, w.scales, w.biases, True, 64, bits)
            got = weights_module.half_qmm(x, w).astype(mx.float32)
            rel = mx.sqrt(mx.mean((got - ref) ** 2) / mx.mean(ref**2)).item()
            self.assertLess(rel, 0.01)

    def test_ple_gate_matches_reference(self):
        mx.random.seed(14)
        h_dim = 256
        for rows in (1, 8, 16):
            kv = mx.random.normal((rows, 5 * h_dim), dtype=mx.float32) * 0.2
            h = mx.random.normal((rows, 4 * h_dim), dtype=mx.float32) * 0.2
            nk = mx.random.normal((4 * h_dim,), dtype=mx.float32) * 0.1
            nq = mx.random.normal((4 * h_dim,), dtype=mx.float32) * 0.1
            nc = mx.random.normal((4 * h_dim,), dtype=mx.float32) * 0.1
            key = model_module.rms(kv[:, : 4 * h_dim], nk, h_dim).reshape(-1, 4, h_dim)
            query = model_module.rms(h, nq, h_dim).reshape(-1, 4, h_dim)
            val_ref = model_module._ple_value(key, query, kv[:, 4 * h_dim :], h_dim**-0.5)
            norm_ref = model_module.rms(val_ref, nc, h_dim)
            threads = min(h_dim // 4, 256)
            val_got, norm_got = model_module._ple_gate(
                inputs=[kv, h, nk, nq, nc],
                template=[("H", h_dim), ("STREAMS", 4), ("PER", h_dim // threads), ("NK", nk.size), ("NQ", nq.size), ("NC", nc.size)],
                grid=(threads * 4, rows, 1),
                threadgroup=(threads, 1, 1),
                output_shapes=[(rows, 4 * h_dim), (rows, 4 * h_dim)],
                output_dtypes=[mx.float32, mx.float32],
            )
            np.testing.assert_allclose(np.array(val_got), np.array(val_ref), atol=1e-5)
            np.testing.assert_allclose(np.array(norm_got), np.array(norm_ref), atol=1e-5)

    def test_ple_add_norm_and_write_only_match_reference(self):
        mx.random.seed(15)
        h_dim = 256
        keep, taps, dilation = 9, 4, 3
        threads = min(h_dim // 4, 256)
        per = h_dim // threads
        for parents in ([-1], list(range(-1, 7)), [-1, 0, 0, 1, 1, 2, 2, 3, 3, 4, 4, 5]):
            rows = model_module.Rows(parents)
            count = len(parents)
            h = mx.random.normal((count, 4 * h_dim), dtype=mx.float32) * 0.2
            val = mx.random.normal((count, 4 * h_dim), dtype=mx.float32) * 0.2
            kept = mx.random.normal((keep, 4 * h_dim), dtype=mx.float32) * 0.2
            normed = mx.random.normal((count, 4 * h_dim), dtype=mx.float32) * 0.2
            conv = mx.random.normal((4 * h_dim, taps), dtype=mx.float32) * 0.1
            norm_w = mx.random.normal((4 * h_dim,), dtype=mx.float32) * 0.1
            hist = mx.concatenate([kept, normed])
            h_ref = h + (val + model_module.conv_rows(hist, conv, rows, keep, dilation))
            n_ref = model_module.rms(h_ref, norm_w, h_dim)
            back = rows.ple_back(taps, keep, dilation)
            for do_norm in (0, 1):
                nw = norm_w if do_norm else h
                h_got, n_got = model_module._ple_add_norm(
                    inputs=[h, val, kept, normed, conv, back, nw],
                    template=[
                        ("H", h_dim), ("STREAMS", 4), ("PER", per),
                        ("TAPS", taps), ("KEEP", keep), ("COUNT", count),
                        ("NORM", nw.size), ("DO_NORM", do_norm),
                    ],
                    grid=(threads * 4, count, 1),
                    threadgroup=(threads, 1, 1),
                    output_shapes=[(count, 4 * h_dim), (count, 4 * h_dim) if do_norm else (1,)],
                    output_dtypes=[mx.float32, mx.float32],
                )
                np.testing.assert_allclose(np.array(h_got), np.array(h_ref), atol=1e-5)
                if do_norm:
                    np.testing.assert_allclose(np.array(n_got), np.array(n_ref), atol=1e-5)
            x = mx.random.normal((count, h_dim), dtype=mx.float32) * 0.2
            inj = mx.random.normal((count, 4), dtype=mx.float32) * 0.2
            w_ref = model_module.write(h, x, inj)
            w_got, w_n = model_module.streams.written(h, x, inj, None, h_dim, mx.float32)
            self.assertIsNone(w_n)
            np.testing.assert_allclose(np.array(w_got), np.array(w_ref), atol=1e-5)


if __name__ == "__main__":
    unittest.main()
