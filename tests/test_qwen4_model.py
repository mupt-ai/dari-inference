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

        def packed(*shape):
            w = mx.array(rng.standard_normal(shape).astype(np.float32))
            return Packed(*mx.quantize(w, 64, 4), 4, 64)

        gate, up = packed(count, inter, k), packed(count, inter, k)
        down = packed(count, k, inter)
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
        np.testing.assert_allclose(np.array(got), np.array(want), atol=2e-2 * scale)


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

    def test_the_draft_ahead_drafts_and_the_other_gets_its_turns(self):
        decoder = Decoder(self.model, self.draft, 2, flash=object())
        used = []
        for _ in range(60):
            name = decoder._draft()
            used.append(name)
            # The draft model yields six tokens in 60 ms, the head two in 30.
            decoder._yielded(name, *((6, 0.06) if name == "flash" else (2, 0.03)))
        self.assertEqual(used[:4], ["flash", "flash", "head", "head"])
        self.assertEqual(used[4:20], ["flash"] * 16)
        self.assertEqual(used[20:24], ["head"] * 4)
        # The head came back well behind: it waits twice as long for its next.
        self.assertEqual(used[24:56], ["flash"] * 32)
        self.assertEqual(used[56:60], ["head"] * 4)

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


if __name__ == "__main__":
    unittest.main()
