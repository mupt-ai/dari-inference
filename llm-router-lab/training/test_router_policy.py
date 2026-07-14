from __future__ import annotations

import unittest

import torch

from router_policy import action_space, policy_loss, prompt_token_ids


class MappingTokenizer:
    def apply_chat_template(self, _messages: object, **_kwargs: object) -> dict[str, list[int]]:
        return {"input_ids": [10, 20, 30], "attention_mask": [1, 1, 1]}


class PolicyLossTest(unittest.TestCase):
    def test_prompt_tokens_accept_transformers_mapping_result(self) -> None:
        self.assertEqual(prompt_token_ids(MappingTokenizer(), {"messages": []}), [10, 20, 30])

    def test_action_space_unions_censored_candidate_rows_in_cost_order(self) -> None:
        rows = [
            {"outcomes": [{"modelId": "b", "costRung": 2}]},
            {"outcomes": [{"modelId": "a", "costRung": 1}, {"modelId": "c", "costRung": 3}]},
        ]
        self.assertEqual(action_space(rows), ["a", "b", "c"])

    def test_reward_moves_probability_toward_the_better_action(self) -> None:
        logits = torch.tensor([0.0, 0.0, 0.0], requires_grad=True)
        rewards = torch.tensor([-10.0, 0.95, 0.9])
        offered = torch.tensor([True, True, True])
        loss, components = policy_loss(logits, rewards, offered, None, 0.0, 0.0)
        loss.backward()
        self.assertGreater(logits.grad[0].item(), 0)
        self.assertLess(logits.grad[1].item(), 0)
        self.assertGreater(components["expected_reward"].item(), -3)

    def test_unoffered_action_gets_no_gradient(self) -> None:
        logits = torch.tensor([0.0, 0.0, 100.0], requires_grad=True)
        rewards = torch.tensor([1.0, -10.0, 100.0])
        offered = torch.tensor([True, True, False])
        loss, _ = policy_loss(logits, rewards, offered, 0, 0.05, 0.01)
        loss.backward()
        self.assertEqual(logits.grad[2].item(), 0.0)


if __name__ == "__main__":
    unittest.main()
