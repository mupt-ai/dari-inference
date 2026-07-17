from __future__ import annotations

import unittest
from types import SimpleNamespace

import torch

from router_dpo import (
    action_space,
    dpo_row_loss,
    encode_features,
    mask_action_logits,
    prompt_token_ids,
)


class MappingTokenizer:
    def apply_chat_template(self, _messages: object, **_kwargs: object) -> dict[str, list[int]]:
        return {"input_ids": [10, 20, 30], "attention_mask": [1, 1, 1]}


class FakeTransformer(torch.nn.Module):
    def forward(self, *_args: object, **_kwargs: object) -> SimpleNamespace:
        hidden = torch.tensor([[[1.0, 2.0], [3.0, 4.0], [5.0, 6.0]]])
        return SimpleNamespace(last_hidden_state=hidden)


class FakePeftPolicy(torch.nn.Module):
    def __init__(self) -> None:
        super().__init__()
        self.transformer = FakeTransformer()
        self.called = False

    def get_base_model(self) -> SimpleNamespace:
        return SimpleNamespace(model=self.transformer)

    def forward(self, *_args: object, **_kwargs: object) -> None:
        self.called = True
        self.transformer()


class RouterDpoTest(unittest.TestCase):
    def test_prompt_tokens_accept_batch_encoding_shape(self) -> None:
        self.assertEqual(prompt_token_ids(MappingTokenizer(), {"messages": []}), [10, 20, 30])

    def test_dpo_gradient_increases_chosen_margin(self) -> None:
        logits = torch.tensor([0.0, 0.0], requires_grad=True)
        reference = torch.tensor([0.0, 0.0])
        preferences = [{"chosenModelId": "strong", "rejectedModelId": "cheap", "weight": 1.0}]
        loss, _ = dpo_row_loss(
            logits,
            reference,
            preferences,
            ["cheap", "strong"],
            ["cheap", "strong"],
            beta=0.1,
        )
        loss.backward()
        self.assertGreater(logits.grad[0].item(), 0)
        self.assertLess(logits.grad[1].item(), 0)

    def test_action_space_uses_every_row_and_cost_order(self) -> None:
        rows = [
            {"outcomes": [{"modelId": "mid", "costRung": 2}]},
            {
                "outcomes": [
                    {"modelId": "strong", "costRung": 3},
                    {"modelId": "cheap", "costRung": 1},
                ],
            },
        ]
        self.assertEqual(action_space(rows), ["cheap", "mid", "strong"])

    def test_feature_encoding_calls_the_peft_policy(self) -> None:
        policy = FakePeftPolicy()
        features = encode_features(
            MappingTokenizer(),
            policy,
            [{"messages": []}],
            torch.device("cpu"),
        )
        self.assertTrue(policy.called)
        torch.testing.assert_close(features, torch.tensor([[5.0, 6.0]]))

    def test_action_mask_excludes_unoffered_logits(self) -> None:
        masked = mask_action_logits(
            torch.tensor([1.0, 100.0, 2.0]),
            ["cheap", "unavailable", "strong"],
            ["cheap", "strong"],
        )
        self.assertEqual(masked.tolist(), [1.0, -torch.inf, 2.0])

    def test_pair_weight_scales_loss(self) -> None:
        logits = torch.tensor([0.0, 0.0])
        reference = torch.tensor([0.0, 0.0])
        full, _ = dpo_row_loss(
            logits,
            reference,
            [{"chosenModelId": "b", "rejectedModelId": "a", "weight": 1.0}],
            ["a", "b"],
            ["a", "b"],
            0.1,
        )
        weak, _ = dpo_row_loss(
            logits,
            reference,
            [{"chosenModelId": "b", "rejectedModelId": "a", "weight": 0.05}],
            ["a", "b"],
            ["a", "b"],
            0.1,
        )
        self.assertAlmostEqual(weak.item(), full.item() * 0.05, places=6)


if __name__ == "__main__":
    unittest.main()
