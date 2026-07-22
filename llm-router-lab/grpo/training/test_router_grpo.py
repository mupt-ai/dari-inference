import unittest

import torch

from router_grpo import (
    ConstrainedChoices,
    action_completion,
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


if __name__ == "__main__":
    unittest.main()
