import unittest

from policy_requests import parse_sample_request, parse_update_request


class PolicyRequestsTest(unittest.TestCase):
    def test_parses_sample_request(self) -> None:
        request = parse_sample_request(
            {
                "messages": [{"role": "user", "content": "route this"}],
                "actions": ["A", "B"],
                "leaseTurns": [5, 10],
                "seed": 7,
            }
        )

        self.assertEqual(request.actions, ["A", "B"])
        self.assertEqual(request.seed, 7)

    def test_parses_update_request(self) -> None:
        request = parse_update_request(
            {
                "updateId": "group-1",
                "policyVersion": 2,
                "decisions": [
                    {
                        "messages": [{"role": "user", "content": "route this"}],
                        "actions": ["A", "B"],
                "leaseTurns": [5, 10],
                        "completionTokenIds": [10, 11],
                        "oldTokenLogprobs": [-0.1, -0.2],
                        "thinkingTokenCount": 1,
                "forcedThinkingSuffixTokenCount": 1,
                        "advantage": 1.5,
                        "weight": 0.5,
                    }
                ],
            }
        )

        self.assertEqual(request.update_id, "group-1")
        self.assertEqual(request.policy_version, 2)
        self.assertEqual(request.decisions[0].completion_token_ids, [10, 11])
        self.assertEqual(request.decisions[0].thinking_token_count, 1)

    def test_rejects_invalid_decision_at_the_boundary(self) -> None:
        with self.assertRaisesRegex(
            ValueError,
            "completionTokenIds and oldTokenLogprobs lengths differ",
        ):
            parse_update_request(
                {
                    "updateId": "group-1",
                    "policyVersion": 0,
                    "decisions": [
                        {
                            "messages": [{"role": "user", "content": "route this"}],
                            "actions": ["A", "B"],
                "leaseTurns": [5, 10],
                            "completionTokenIds": [10, 11],
                            "oldTokenLogprobs": [-0.1],
                            "thinkingTokenCount": 0,
                "forcedThinkingSuffixTokenCount": 0,
                            "advantage": 1,
                            "weight": 1,
                        }
                    ],
                }
            )


if __name__ == "__main__":
    unittest.main()
