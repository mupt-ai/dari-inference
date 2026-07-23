import unittest

import torch

from router_grpo import (
    ConstrainedChoices,
    action_completion,
    batched_constrained_completion_logprobs,
    clipped_grpo_loss,
    constrained_completion_logprobs,
    prompt_token_ids,
)


class RouterGrpoTest(unittest.TestCase):
    def test_prompt_token_ids_accepts_dict_like_batch_encoding(self) -> None:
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

        self.assertEqual(prompt_token_ids(Tokenizer(), [{"role": "user"}]), [11, 12, 13])

    def test_action_completion_is_minimal_json(self) -> None:
        self.assertEqual(action_completion("A"), '{"action":"A"}')
        self.assertEqual(action_completion("AA"), '{"action":"AA"}')
        with self.assertRaises(ValueError):
            action_completion("model-a")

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
                self.parameter = torch.nn.Parameter(torch.zeros(()))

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
                logits = kept.unsqueeze(-1) * 0.03 + vocab_offsets * 0.2 + self.parameter
                return type("Output", (), {"logits": logits})()

        model = CausalFake()
        choices = ConstrainedChoices(
            actions=("A", "B"),
            completions=("a", "b"),
            token_ids=((2, 3), (2, 4)),
        )
        decisions = [
            ([5, 5, 5, 5], [2, 3], choices),
            ([4, 4], [2, 4], choices),
            ([6, 5, 4, 3, 2, 1], [2, 3], choices),
        ]

        batched = batched_constrained_completion_logprobs(model, decisions, temperature=1.0)

        self.assertEqual(len(batched), len(decisions))
        for (prompt_ids, completion_ids, decision_choices), batched_row in zip(decisions, batched):
            sequential = constrained_completion_logprobs(
                model,
                prompt_ids=prompt_ids,
                completion_ids=completion_ids,
                choices=decision_choices,
                temperature=1.0,
            )
            torch.testing.assert_close(batched_row, sequential, rtol=1e-6, atol=1e-6)
            loss_batched, clip_batched = clipped_grpo_loss(
                batched_row, sequential.detach(), advantage=1.5, clip_epsilon=0.2
            )
            loss_sequential, clip_sequential = clipped_grpo_loss(
                sequential, sequential.detach(), advantage=1.5, clip_epsilon=0.2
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
                [([1, 1], [9, 9], choices)],
                temperature=1.0,
            )


if __name__ == "__main__":
    unittest.main()
