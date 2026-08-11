import json
import unittest

from serve_router_grpo_stages import generic_selector_messages, required_seed


class ServeRouterGrpoStagesTest(unittest.TestCase):
    def test_generic_selector_messages_replaces_only_agent_conversation(self) -> None:
        payload = {
            "candidate_actions": [{"action": "A"}, {"action": "B"}],
            "imported_evals": [{"id": "eval"}],
            "previous_action": "A",
            "cost_estimates": [{"action": "A"}],
            "messages": [{"role": "user", "content": "old task"}],
        }
        template = [
            {"role": "system", "content": "pick an action"},
            {"role": "user", "content": json.dumps(payload)},
        ]

        result = generic_selector_messages(template, "fix the café worker")
        routed_payload = json.loads(result[1]["content"])

        self.assertEqual(result[0], template[0])
        self.assertEqual(routed_payload["candidate_actions"], payload["candidate_actions"])
        self.assertEqual(routed_payload["imported_evals"], payload["imported_evals"])
        self.assertEqual(routed_payload["cost_estimates"], payload["cost_estimates"])
        self.assertIsNone(routed_payload["previous_action"])
        self.assertEqual(
            routed_payload["messages"],
            [{"role": "user", "content": "fix the café worker"}],
        )
        self.assertEqual(json.loads(template[1]["content"]), payload)

    def test_generic_selector_messages_requires_json_user_payload(self) -> None:
        with self.assertRaisesRegex(ValueError, "selector payload"):
            generic_selector_messages([{"role": "system", "content": "route"}], "task")
        with self.assertRaises(json.JSONDecodeError):
            generic_selector_messages([{"role": "user", "content": "not json"}], "task")

    def test_required_seed_rejects_bool_and_negative_values(self) -> None:
        self.assertEqual(required_seed(0), 0)
        for value in (True, -1, 1.5, "7"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                required_seed(value)


if __name__ == "__main__":
    unittest.main()
