from pathlib import Path
import unittest
from unittest.mock import patch

import torch

from training_loop import TrainingDecision, _batches, train_step


def decision(tokens: int) -> TrainingDecision:
    return TrainingDecision(
        prompt_ids=list(range(tokens - 1)),
        actions=["A", "B"],
        lease_turns=[],
        completion_token_ids=[1],
        old_token_logprobs=[-0.5],
        advantage=1.0,
        weight=1.0,
        thinking_token_count=0,
        forced_thinking_suffix_token_count=0,
    )


class TrainingPackagingTest(unittest.TestCase):
    def test_modal_image_includes_the_training_loop(self) -> None:
        source = Path(__file__).with_name("modal_serve_router_grpo.py").read_text()
        self.assertIn(
            '.add_local_file(str(TRAINING_DIR / "training_loop.py"), "/root/training_loop.py")',
            source,
        )


class TrainingStepTest(unittest.TestCase):
    def test_updates_the_policy_from_recorded_logprobs_and_advantage(self) -> None:
        class Policy(torch.nn.Module):
            def __init__(self) -> None:
                super().__init__()
                self.logprob = torch.nn.Parameter(torch.tensor(-0.5))

        class Tokenizer:
            def encode(self, text: str, add_special_tokens: bool) -> list[int]:
                return [ord(character) for character in text]

        policy = Policy()
        optimizer = torch.optim.SGD(policy.parameters(), lr=0.1)

        def current_logprobs(model, requests, temperature):
            return [model.logprob.expand(len(request.completion_ids)) for request in requests]

        with patch(
            "training_loop.batched_constrained_completion_logprobs",
            side_effect=current_logprobs,
        ):
            result = train_step(
                policy,
                Tokenizer(),
                optimizer,
                [decision(1)],
                temperature=1.0,
                clip_epsilon=0.2,
                max_grad_norm=1.0,
            )

        self.assertAlmostEqual(result.loss, -1.0)
        self.assertAlmostEqual(result.clip_fraction, 0.0)
        self.assertGreater(float(policy.logprob.detach()), -0.5)


class TrainingBatchesTest(unittest.TestCase):
    def test_count_limit_without_budget(self) -> None:
        chunks = _batches([decision(10)] * 5, max_count=2, token_budget=0)
        self.assertEqual([len(chunk) for chunk in chunks], [2, 2, 1])

    def test_token_budget_closes_chunks_before_count(self) -> None:
        ordered = [decision(3000), decision(3000), decision(8000), decision(8000)]
        chunks = _batches(ordered, max_count=4, token_budget=9000)
        self.assertEqual([len(chunk) for chunk in chunks], [2, 1, 1])

    def test_oversized_decision_still_runs_alone(self) -> None:
        chunks = _batches([decision(12000)], max_count=4, token_budget=9000)
        self.assertEqual([len(chunk) for chunk in chunks], [1])
        total = sum(len(chunk) for chunk in chunks)
        self.assertEqual(total, 1)

    def test_every_decision_is_packed_exactly_once(self) -> None:
        ordered = [decision(size) for size in (100, 200, 4000, 4500, 8100, 8100, 300)]
        chunks = _batches(ordered, max_count=3, token_budget=9000)
        flattened = [d for chunk in chunks for d in chunk]
        self.assertEqual(len(flattened), len(ordered))
        for chunk in chunks:
            tokens = sum(len(d.prompt_ids) + len(d.completion_token_ids) for d in chunk)
            self.assertTrue(len(chunk) == 1 or tokens <= 9000)


if __name__ == "__main__":
    unittest.main()
