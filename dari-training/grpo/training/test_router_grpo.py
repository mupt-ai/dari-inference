import math
import unittest

import torch

from model_family import model_family_for, template_token_ids
from meta import MetaFamily
from qwen import QwenFamily
from router_grpo import (
    CompletionLogprobRequest,
    ConstrainedChoices,
    action_completion,
    batched_constrained_completion_logprobs,
    clipped_grpo_loss,
    constrained_completion_logprobs,
)


class RouterGrpoTest(unittest.TestCase):
    def test_template_token_ids_accepts_dict_like_batch_encoding(self) -> None:
        class BatchEncodingLike:
            def keys(self):
                return ["input_ids"]

            def __contains__(self, key):
                return key == "input_ids"

            def __getitem__(self, key):
                if key != "input_ids":
                    raise KeyError(key)
                return [[11, 12, 13]]

        class Tokenizer:
            def apply_chat_template(self, *args, **kwargs):
                return BatchEncodingLike()

        self.assertEqual(template_token_ids(Tokenizer(), [{"role": "user"}]), [11, 12, 13])

    def test_action_completion_is_minimal_json(self) -> None:
        self.assertEqual(action_completion("A"), '{"action":"A"}')
        self.assertEqual(action_completion("AA"), '{"action":"AA"}')
        self.assertEqual(action_completion("A", 10), '{"action":"A","turns":10}')
        self.assertEqual(action_completion("C:low", 6), '{"action":"C:low","turns":6}')
        with self.assertRaises(ValueError):
            action_completion("model-a")
        with self.assertRaises(ValueError):
            action_completion("C:")
        with self.assertRaises(ValueError):
            action_completion("A", 0)

    def test_constraint_advances_only_along_known_sequences(self) -> None:
        choices = ConstrainedChoices(
            actions=("A", "B"),
            completions=("a", "b"),
            token_ids=((1, 2), (1, 3)),
        )
        self.assertEqual(choices.allowed_tokens([], 99), [1])
        self.assertEqual(choices.allowed_tokens([1], 99), [2, 3])
        self.assertEqual(choices.allowed_tokens([1, 2], 99), [99])
        self.assertEqual(choices.completion_for_tokens([1, 3]), "b")

    def test_clipped_loss_uses_complete_action_probability_ratio(self) -> None:
        old = torch.tensor([-1.0, -1.0])
        unchanged, clipped = clipped_grpo_loss(old, old, advantage=2.0, clip_epsilon=0.2)
        self.assertAlmostEqual(float(unchanged), -2.0)
        self.assertEqual(float(clipped), 0.0)

        much_likely = torch.tensor([0.0, 0.0])
        positive, clipped = clipped_grpo_loss(much_likely, old, advantage=2.0, clip_epsilon=0.2)
        self.assertAlmostEqual(float(positive), -2.4, places=5)
        self.assertEqual(float(clipped), 1.0)

        small_per_token_change = torch.tensor([-0.9, -0.9])
        summed, clipped = clipped_grpo_loss(
            small_per_token_change,
            old,
            advantage=2.0,
            clip_epsilon=0.5,
        )
        self.assertAlmostEqual(float(summed), -2.0 * torch.exp(torch.tensor(0.2)).item(), places=5)
        self.assertEqual(float(clipped), 0.0)

    def test_clipped_loss_keeps_the_action_at_full_weight_beside_thinking(self) -> None:
        # Two thinking tokens then two action tokens, every token drifting by
        # the same 0.1. The action term stays the summed ratio (exp(0.2)); the
        # thinking term is the per-token mean (exp(0.1)), so a longer rationale
        # cannot outweigh the tokens that pick the action.
        old = torch.full((4,), -1.0)
        new = torch.full((4,), -0.9)
        loss, clipped = clipped_grpo_loss(
            new, old, advantage=1.0, clip_epsilon=0.5, thinking_token_count=2
        )
        expected = torch.exp(torch.tensor(0.2)) + torch.exp(torch.tensor(0.1))
        self.assertAlmostEqual(float(loss), -float(expected), places=5)
        self.assertEqual(float(clipped), 0.0)

        # Same action drift with five times the thinking: the action term is
        # untouched and the thinking term stays length-neutral.
        long_old = torch.full((12,), -1.0)
        long_new = torch.full((12,), -0.9)
        long_loss, _ = clipped_grpo_loss(
            long_new, long_old, advantage=1.0, clip_epsilon=0.5, thinking_token_count=10
        )
        self.assertAlmostEqual(float(long_loss), float(loss), places=5)

    def test_clipped_loss_requires_an_action_segment(self) -> None:
        logprobs = torch.full((2,), -1.0)
        with self.assertRaises(ValueError):
            clipped_grpo_loss(
                logprobs, logprobs, advantage=1.0, clip_epsilon=0.2, thinking_token_count=2
            )

    def test_thinking_logprobs_are_free_form_until_the_forced_closer(self) -> None:
        class Model:
            def __init__(self):
                self.parameter = torch.nn.Parameter(torch.zeros(()))

            def parameters(self):
                return iter([self.parameter])

            def __call__(self, **kwargs):
                logits = torch.zeros((1, kwargs["logits_to_keep"], 6))
                logits[0, 0, 1] = 4.0
                return type("Output", (), {"logits": logits})()

        choices = ConstrainedChoices(
            actions=("A", "B"),
            completions=("a", "b"),
            token_ids=((2, 3), (2, 4)),
        )
        logprobs = constrained_completion_logprobs(
            Model(),
            prompt_ids=[5, 5],
            completion_ids=[1, 0, 2, 3],
            choices=choices,
            temperature=1.0,
            thinking_token_count=2,
            forced_thinking_suffix_token_count=1,
        )

        # The first thinking token competes with the whole vocabulary, so a
        # peaked distribution shows up as a logprob near zero rather than the
        # exact zero a constrained position would give.
        self.assertLess(float(logprobs[0]), 0.0)
        self.assertGreater(float(logprobs[0]), -0.2)
        # The closer is forced, so it is scored against itself: exactly zero,
        # matching the 0.0 the sampler recorded for it.
        self.assertEqual(float(logprobs[1]), 0.0)
        # The action keeps its constrained log-softmax over the two choices.
        self.assertAlmostEqual(float(logprobs[2]), 0.0)
        self.assertAlmostEqual(float(logprobs[3]), float(torch.log(torch.tensor(0.5))), places=5)

    def test_thinking_end_token_must_exist(self) -> None:
        class Tokenizer:
            unk_token_id = 0

            def convert_tokens_to_ids(self, token):
                return 0

        with self.assertRaises(ValueError):
            QwenFamily().thinking_stop_token_id(Tokenizer())

    def test_completion_logprobs_request_only_completion_logits(self) -> None:
        class Model:
            def __init__(self):
                self.parameter = torch.nn.Parameter(torch.zeros(()))
                self.logits_to_keep = None

            def parameters(self):
                return iter([self.parameter])

            def __call__(self, **kwargs):
                self.logits_to_keep = kwargs["logits_to_keep"]
                logits = torch.zeros((1, 3, 6))
                logits[0, 1, 3] = 1.0
                logits[0, 1, 4] = -1.0
                return type("Output", (), {"logits": logits})()

        model = Model()
        choices = ConstrainedChoices(
            actions=("A", "B"),
            completions=("a", "b"),
            token_ids=((2, 3), (2, 4)),
        )
        logprobs = constrained_completion_logprobs(
            model,
            prompt_ids=[5, 5, 5, 5],
            completion_ids=[2, 3],
            choices=choices,
            temperature=1.0,
        )

        self.assertEqual(model.logits_to_keep, 3)
        self.assertEqual(logprobs.shape, (2,))
        self.assertAlmostEqual(float(logprobs[0]), 0.0)
        self.assertGreater(float(logprobs[1]), -0.2)


    def test_batched_completion_logprobs_match_sequential(self) -> None:
        class CausalFake:
            vocab = 8

            def __init__(self):
                self.parameter = torch.nn.Parameter(torch.tensor(0.03))

            def parameters(self):
                return iter([self.parameter])

            def __call__(self, input_ids, attention_mask, use_cache, logits_to_keep, position_ids=None):
                ids = input_ids.to(torch.float32) * attention_mask.to(torch.float32)
                if position_ids is None:
                    positions = (
                        torch.arange(input_ids.shape[1], dtype=torch.float32)
                        .unsqueeze(0)
                        .expand_as(ids)
                    )
                else:
                    positions = position_ids.to(torch.float32)
                signature = torch.cumsum(ids * (positions + 1.0), dim=1)
                kept = signature[:, -logits_to_keep:]
                vocab_offsets = torch.arange(self.vocab, dtype=torch.float32).view(1, 1, -1)
                logits = kept.unsqueeze(-1) * vocab_offsets * self.parameter + vocab_offsets * 0.2
                return type("Output", (), {"logits": logits})()

        model = CausalFake()
        choices = ConstrainedChoices(
            actions=("A", "B"),
            completions=("a", "b"),
            token_ids=((2, 3), (2, 4)),
        )
        decisions = [
            CompletionLogprobRequest([5, 5, 5, 5], [2, 3], choices),
            CompletionLogprobRequest([4, 4], [2, 4], choices),
            CompletionLogprobRequest([6, 5, 4, 3, 2, 1], [2, 3], choices),
            # A thinking segment shifts where the constrained action starts.
            CompletionLogprobRequest([7, 7], [6, 5, 2, 4], choices, 2, 1),
        ]

        batched = batched_constrained_completion_logprobs(model, decisions, temperature=1.0)

        self.assertEqual(len(batched), len(decisions))
        for request, batched_row in zip(decisions, batched):
            sequential = constrained_completion_logprobs(
                model,
                prompt_ids=request.prompt_ids,
                completion_ids=request.completion_ids,
                choices=request.choices,
                temperature=1.0,
                thinking_token_count=request.thinking_token_count,
                forced_thinking_suffix_token_count=request.forced_thinking_suffix_token_count,
            )
            torch.testing.assert_close(batched_row, sequential, rtol=1e-6, atol=1e-6)
            batched_gradient = torch.autograd.grad(
                batched_row.sum(), model.parameter, retain_graph=True
            )[0]
            sequential_gradient = torch.autograd.grad(
                sequential.sum(), model.parameter, retain_graph=True
            )[0]
            torch.testing.assert_close(
                batched_gradient, sequential_gradient, rtol=1e-5, atol=1e-5
            )
            loss_batched, clip_batched = clipped_grpo_loss(
                batched_row,
                sequential.detach(),
                advantage=1.5,
                clip_epsilon=0.2,
                thinking_token_count=request.thinking_token_count,
            )
            loss_sequential, clip_sequential = clipped_grpo_loss(
                sequential,
                sequential.detach(),
                advantage=1.5,
                clip_epsilon=0.2,
                thinking_token_count=request.thinking_token_count,
            )
            torch.testing.assert_close(loss_batched, loss_sequential, rtol=1e-6, atol=1e-6)
            self.assertEqual(float(clip_batched), float(clip_sequential))

    def test_batched_completion_logprobs_reject_unknown_completion(self) -> None:
        class NeverCalled:
            def parameters(self):
                return iter([torch.nn.Parameter(torch.zeros(()))])

            def __call__(self, **kwargs):
                raise AssertionError("model must not be called for invalid completions")

        choices = ConstrainedChoices(
            actions=("A", "B"),
            completions=("a", "b"),
            token_ids=((2, 3), (2, 4)),
        )
        with self.assertRaises(ValueError):
            batched_constrained_completion_logprobs(
                NeverCalled(),
                [CompletionLogprobRequest([1, 1], [9, 9], choices)],
                temperature=1.0,
            )
        # A thinking count that swallows the action leaves nothing constrained.
        with self.assertRaises(ValueError):
            batched_constrained_completion_logprobs(
                NeverCalled(),
                [CompletionLogprobRequest([1, 1], [2, 3], choices, 2, 1)],
                temperature=1.0,
            )


class ScriptedTokenizer:
    """Fixed vocabulary: 4,5 spell action A, 4,6 spell action B, 9 closes thinking."""

    eos_token_id = 15
    pad_token_id = None
    unk_token_id = 0

    def __init__(self) -> None:
        self.enable_thinking: bool | None = None

    def apply_chat_template(self, messages, tokenize, add_generation_prompt, enable_thinking):
        self.enable_thinking = enable_thinking
        return [[1, 2, 3]]

    def encode(self, text, add_special_tokens=False):
        from qwen import THINKING_TRUNCATION_TEXT

        if text == THINKING_TRUNCATION_TEXT:
            return [11, 12]
        if text.endswith('"A"}'):
            return [4, 5]
        return [4, 6, 6] if '"BB"' in text else [4, 6]

    def convert_tokens_to_ids(self, token):
        return 9 if token == "</think>" else 0

    def decode(self, token_ids, skip_special_tokens=True):
        del skip_special_tokens
        return " ".join(str(token_id) for token_id in token_ids)


class ScriptedModel:
    """Replays scripted generations; call one is thinking, call two the action."""

    def __init__(self, *scripts: list[int]) -> None:
        self.parameter = torch.nn.Parameter(torch.zeros(()))
        self.scripts = list(scripts)
        self.calls: list[dict] = []

    def parameters(self):
        return iter([self.parameter])

    def generate(self, input_ids, **kwargs):
        produced = self.scripts[len(self.calls)]
        self.calls.append(kwargs)
        sequences = torch.cat(
            [input_ids, torch.tensor([produced], dtype=torch.long)], dim=1
        )
        scores = tuple(torch.zeros((1, 16)) for _ in produced)
        return type("Output", (), {"sequences": sequences, "scores": scores})()


class ScriptedBatchTokenizer(ScriptedTokenizer):
    """Prompt length follows the message content, to exercise left padding."""

    def apply_chat_template(self, messages, tokenize, add_generation_prompt, enable_thinking):
        self.enable_thinking = enable_thinking
        return [list(range(1, len(messages[0]["content"]) + 1))]


class ScriptedBatchModel:
    """Replays per-row scripted generations for one batched call.

    Row 0's sampled token is given a dominant logit and every other row is left
    uniform, so a logprob read from the wrong row is visible in the value.
    """

    def __init__(self, *calls: list[list[int]]) -> None:
        self.parameter = torch.nn.Parameter(torch.zeros(()))
        self.scripts = list(calls)
        self.calls: list[dict] = []

    def parameters(self):
        return iter([self.parameter])

    def generate(self, input_ids, **kwargs):
        produced = self.scripts[len(self.calls)]
        self.calls.append({**kwargs, "input_ids": input_ids})
        rows = torch.tensor(produced, dtype=torch.long)
        scores = []
        for step in range(rows.shape[1]):
            logits = torch.zeros((len(produced), 16))
            logits[0, produced[0][step]] = 20.0
            scores.append(logits)
        return type(
            "Output",
            (),
            {"sequences": torch.cat([input_ids, rows], dim=1), "scores": tuple(scores)},
        )()


class LeaseChoicesTest(unittest.TestCase):
    def test_lease_menu_expands_to_the_cross_product(self) -> None:
        from router_grpo import constrained_choices

        class Tok:
            def encode(self, text, add_special_tokens=False):
                # Distinct ids per full completion string.
                return [hash(text) % 10_000, len(text)]

        choices = constrained_choices(Tok(), ["A", "B"], [5, 10, 30])
        self.assertEqual(len(choices.completions), 6)
        self.assertIn('{"action":"A","turns":5}', choices.completions)
        self.assertIn('{"action":"B","turns":30}', choices.completions)

    def test_free_form_lease_range_decodes_digit_by_digit(self) -> None:
        from router_grpo import constrained_choices

        class CharTok:
            def encode(self, text, add_special_tokens=False):
                return [ord(char) for char in text]

        eos = 0
        choices = constrained_choices(CharTok(), ["A", "B"], list(range(5, 201)))
        self.assertEqual(len(choices.completions), 2 * 196)
        prefix = [ord(char) for char in '{"action":"A","turns":1']
        # After "1" the lease may continue as 10-19 or 100-199, never stop at 1.
        self.assertEqual(
            choices.allowed_tokens(prefix, eos),
            sorted(ord(digit) for digit in "0123456789"),
        )
        prefix += [ord("7")]
        self.assertEqual(
            choices.allowed_tokens(prefix, eos),
            sorted([ord("}")] + [ord(digit) for digit in "0123456789"]),
        )
        prefix += [ord("}")]
        self.assertEqual(choices.allowed_tokens(prefix, eos), [eos])
        self.assertEqual(choices.completion_for_tokens(prefix), '{"action":"A","turns":17}')

    def test_finished_rows_stay_inside_the_constraint_while_padding(self) -> None:
        """Rows that finish early keep being queried while longer rows decode;
        everything after the row's eos is padding, not choice prefix."""
        import torch as t
        from router_grpo import ActionSampleRequest, sample_constrained_actions

        tokenizer = ScriptedBatchTokenizer()

        class CheckingModel(ScriptedBatchModel):
            def generate(self, input_ids, **kwargs):
                fn = kwargs.get("prefix_allowed_tokens_fn")
                produced = self.scripts[len(self.calls)]
                if fn is not None:
                    for row, tokens in enumerate(produced):
                        for step in range(1, len(tokens) + 1):
                            grown = t.cat(
                                [input_ids[row], t.tensor(tokens[:step], dtype=t.long)]
                            )
                            allowed = fn(row, grown)
                            if not allowed:
                                raise AssertionError("constraint returned no tokens")
                return super().generate(input_ids, **kwargs)

        # Row 0 finishes in 3 tokens; row 1 needs 4, so row 0 is padded with
        # eos (15) while row 1 still decodes and the constraint keeps firing.
        model = CheckingModel([[4, 5, 15, 15], [4, 6, 6, 15]])
        samples = sample_constrained_actions(
            model,
            tokenizer,
            QwenFamily(),
            [
                ActionSampleRequest([{"role": "user", "content": "abc"}], ["A", "B"], 1),
                ActionSampleRequest([{"role": "user", "content": "abc"}], ["A", "BB"], 2),
            ],
            temperature=1.0,
            max_prompt_tokens=64,
        )
        self.assertEqual(samples[0].completion, '{"action":"A"}')


class SampleBatchedConstrainedActionTest(unittest.TestCase):
    def test_rows_keep_their_own_thinking_action_and_logprobs(self) -> None:
        from router_grpo import ActionSampleRequest, sample_constrained_actions

        tokenizer = ScriptedBatchTokenizer()
        model = ScriptedBatchModel(
            # Row 0 closes thinking after one token; row 1 spends the budget.
            [[7, 9, 15, 15], [7, 8, 8, 8]],
            [[4, 5, 15], [4, 6, 15]],
        )
        samples = sample_constrained_actions(
            model,
            tokenizer,
            QwenFamily(),
            [
                ActionSampleRequest([{"role": "user", "content": "abc"}], ["A", "B"], 1),
                ActionSampleRequest([{"role": "user", "content": "abcde"}], ["A", "B"], 2),
            ],
            temperature=1.0,
            max_prompt_tokens=64,
            max_thinking_tokens=5,
        )

        # The early closer does not absorb the longer row's trailing padding,
        # and the exhausted row gets the transition [11, 12] plus the closer.
        self.assertEqual(samples[0].thinking_token_count, 2)
        self.assertEqual(samples[1].thinking_token_count, 7)
        self.assertEqual(samples[0].forced_thinking_suffix_token_count, 1)
        self.assertEqual(samples[1].forced_thinking_suffix_token_count, 3)
        self.assertEqual(samples[0].completion_token_ids, [7, 9, 4, 5])
        self.assertEqual(samples[1].completion_token_ids, [7, 8, 8, 8, 11, 12, 9, 4, 6])
        self.assertEqual(samples[0].completion, '{"action":"A"}')
        self.assertEqual(samples[1].completion, '{"action":"B"}')
        self.assertEqual(samples[0].reasoning, "7")
        self.assertEqual(samples[1].reasoning, "7 8 8 8")
        # Each row's forced suffix still contributes nothing to the ratio.
        self.assertEqual(samples[0].token_logprobs[1], 0.0)
        self.assertEqual(samples[1].token_logprobs[4:7], [0.0, 0.0, 0.0])

        # Logprobs are read from each row's own column.
        self.assertAlmostEqual(samples[0].token_logprobs[0], 0.0, places=3)
        self.assertAlmostEqual(samples[1].token_logprobs[0], -math.log(16), places=3)

        # The shorter prompt is left-padded so both rows generate from one offset.
        thinking_call = model.calls[0]
        self.assertEqual(thinking_call["attention_mask"].tolist(), [[0, 0, 1, 1, 1], [1] * 5])
        self.assertEqual(thinking_call["input_ids"].tolist()[0], [15, 15, 1, 2, 3])

    def test_rows_may_carry_different_action_sets(self) -> None:
        from router_grpo import ActionSampleRequest, sample_constrained_actions

        tokenizer = ScriptedBatchTokenizer()
        model = ScriptedBatchModel([[4, 5, 15], [4, 6, 15]])
        samples = sample_constrained_actions(
            model,
            tokenizer,
            QwenFamily(),
            [
                ActionSampleRequest([{"role": "user", "content": "abc"}], ["A", "B"], 1),
                ActionSampleRequest([{"role": "user", "content": "abc"}], ["B", "A"], 2),
            ],
            temperature=1.0,
            max_prompt_tokens=64,
        )

        self.assertEqual(samples[0].completion, '{"action":"A"}')
        self.assertEqual(samples[1].completion, '{"action":"B"}')
        self.assertEqual([sample.thinking_token_count for sample in samples], [0, 0])


class SampleConstrainedActionTest(unittest.TestCase):
    def sample(self, model: ScriptedModel, max_thinking_tokens: int):
        from router_grpo import ActionSampleRequest, sample_constrained_actions

        tokenizer = ScriptedTokenizer()
        sampled = sample_constrained_actions(
            model,
            tokenizer,
            QwenFamily(),
            [ActionSampleRequest([{"role": "user", "content": "route"}], ["A", "B"], 1)],
            temperature=1.0,
            max_prompt_tokens=64,
            max_thinking_tokens=max_thinking_tokens,
        )[0]
        return sampled, tokenizer

    def test_truncated_thinking_gets_the_transition_and_closer_forced(self) -> None:
        model = ScriptedModel([7, 8], [4, 5, 15])
        sampled, tokenizer = self.sample(model, max_thinking_tokens=5)

        self.assertTrue(tokenizer.enable_thinking)
        self.assertEqual(model.calls[0]["max_new_tokens"], 4)
        self.assertEqual(sampled.completion, '{"action":"A"}')
        # Budget exhausted: the transition text [11, 12] and closer [9] are
        # forced in so the model answers from its accumulated thinking.
        self.assertEqual(sampled.completion_token_ids, [7, 8, 11, 12, 9, 4, 5])
        self.assertEqual(sampled.thinking_token_count, 5)
        self.assertEqual(sampled.forced_thinking_suffix_token_count, 3)
        # Forced tokens contribute nothing to the policy ratio.
        self.assertEqual(sampled.token_logprobs[2:5], [0.0, 0.0, 0.0])
        self.assertLess(sampled.token_logprobs[0], 0.0)

    def test_emitted_closer_is_not_duplicated(self) -> None:
        model = ScriptedModel([7, 9], [4, 6, 15])
        sampled, _ = self.sample(model, max_thinking_tokens=5)

        self.assertEqual(sampled.completion_token_ids, [7, 9, 4, 6])
        self.assertEqual(sampled.thinking_token_count, 2)
        self.assertEqual(sampled.forced_thinking_suffix_token_count, 1)
        self.assertEqual(sampled.token_logprobs[1], 0.0)
        self.assertEqual(sampled.completion, '{"action":"B"}')

    def test_zero_budget_samples_the_action_directly(self) -> None:
        model = ScriptedModel([4, 5, 15])
        sampled, tokenizer = self.sample(model, max_thinking_tokens=0)

        self.assertFalse(tokenizer.enable_thinking)
        self.assertEqual(len(model.calls), 1)
        self.assertEqual(sampled.thinking_token_count, 0)
        self.assertEqual(sampled.completion_token_ids, [4, 5])


class ScriptedMuseTokenizer:
    """Muse-shaped vocabulary: 9 is <|eom|>, header texts have fixed spellings."""

    eos_token_id = 15
    pad_token_id = None
    unk_token_id = 0

    def __init__(self) -> None:
        self.reasoning_strength: str | None = None

    def apply_chat_template(self, messages, tokenize, add_generation_prompt, reasoning_strength):
        self.reasoning_strength = reasoning_strength
        return [[1, 2, 3]]

    def encode(self, text, add_special_tokens=False):
        from meta import ANSWER_HEADER_TEXT, POST_THINKING_HEADER_TEXT, THINKING_HEADER_TEXT

        if text == THINKING_HEADER_TEXT:
            return [21, 22]
        if text == ANSWER_HEADER_TEXT:
            return [23, 24]
        if text == POST_THINKING_HEADER_TEXT:
            return [25, 23, 24]
        if text.endswith('"A"}'):
            return [4, 5]
        return [4, 6]

    def convert_tokens_to_ids(self, token):
        return 9 if token == "<|eom|>" else 0

    def decode(self, token_ids, skip_special_tokens=True):
        del skip_special_tokens
        return " ".join(str(token_id) for token_id in token_ids)


class MetaFamilyTest(unittest.TestCase):
    def test_reasoning_strength_is_validated(self) -> None:
        with self.assertRaises(ValueError):
            MetaFamily("maximum")
        self.assertEqual(MetaFamily("low").reasoning_strength, "low")

    def test_prompt_forces_the_recipient_header(self) -> None:
        tokenizer = ScriptedMuseTokenizer()
        family = MetaFamily("low")
        self.assertEqual(
            family.prompt_token_ids(tokenizer, [{"role": "user", "content": "route"}], True),
            [1, 2, 3, 21, 22],
        )
        self.assertEqual(
            family.prompt_token_ids(tokenizer, [{"role": "user", "content": "route"}], False),
            [1, 2, 3, 23, 24],
        )
        self.assertEqual(tokenizer.reasoning_strength, "low")

    def test_forced_suffix_closes_thinking_and_reopens_the_answer(self) -> None:
        tokenizer = ScriptedMuseTokenizer()
        family = MetaFamily("low")
        self.assertEqual(family.forced_thinking_suffix_ids(tokenizer, True), [9, 25, 23, 24])
        self.assertEqual(family.forced_thinking_suffix_ids(tokenizer, False), [9, 25, 23, 24])

    def test_sampling_records_muse_thinking_and_forced_transition(self) -> None:
        from router_grpo import ActionSampleRequest, sample_constrained_actions

        tokenizer = ScriptedMuseTokenizer()
        # Thinking stops on <|eom|> (9); the forced transition reopens the
        # answer header before the constrained action tokens.
        model = ScriptedModel([7, 9], [4, 5, 15])
        sampled = sample_constrained_actions(
            model,
            tokenizer,
            MetaFamily("low"),
            [ActionSampleRequest([{"role": "user", "content": "route"}], ["A", "B"], 1)],
            temperature=1.0,
            max_prompt_tokens=64,
            max_thinking_tokens=5,
        )[0]

        self.assertEqual(sampled.completion, '{"action":"A"}')
        self.assertEqual(sampled.completion_token_ids, [7, 9, 25, 23, 24, 4, 5])
        self.assertEqual(sampled.thinking_token_count, 5)
        self.assertEqual(sampled.forced_thinking_suffix_token_count, 4)
        self.assertEqual(sampled.token_logprobs[1:5], [0.0, 0.0, 0.0, 0.0])
        # Sampled reasoning excludes the forced <|eom|>/header transition.
        self.assertEqual(sampled.reasoning, "7")


class ModelFamilyDispatchTest(unittest.TestCase):
    def test_qwen_names_dispatch_with_optional_reasoning_effort(self) -> None:
        family = model_family_for("Qwen/Qwen3.6-35B-A3B")
        self.assertIsInstance(family, QwenFamily)
        self.assertIsNone(family.reasoning_effort)
        for effort in ("low", "medium", "xhigh"):
            family = model_family_for("Qwen/Qwen3.8-27B", effort)
            self.assertIsInstance(family, QwenFamily)
            self.assertEqual(family.reasoning_effort, effort)
        # Qwen3.8 templates have no "high" tier; catch the typo at dispatch.
        with self.assertRaises(ValueError):
            model_family_for("Qwen/Qwen3.8-27B", "high")

    def test_muse_names_require_reasoning_strength(self) -> None:
        family = model_family_for("meta-models/Muse-Glimmer-30B", "low")
        self.assertIsInstance(family, MetaFamily)
        self.assertEqual(family.reasoning_strength, "low")
        with self.assertRaises(ValueError):
            model_family_for("meta-models/Muse-Glimmer-30B")

    def test_unknown_models_are_rejected(self) -> None:
        with self.assertRaises(ValueError):
            model_family_for("mistralai/Mistral-Large-3")


if __name__ == "__main__":
    unittest.main()
