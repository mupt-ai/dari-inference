import unittest

from openai_contract import offered_actions


def request_with_actions(actions: list[str]) -> dict[str, object]:
    return {
        "response_format": {
            "type": "json_schema",
            "json_schema": {
                "name": "anonymous_routing_action",
                "strict": True,
                "schema": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "action": {"type": "string", "enum": actions}
                    },
                    "required": ["action"],
                },
            },
        }
    }


class OfferedActionsTest(unittest.TestCase):
    def test_accepts_multi_letter_actions(self) -> None:
        actions = ["A", "Z", "AA", "AB"]

        self.assertEqual(
            offered_actions(request_with_actions(actions), max_actions=700), actions
        )

    def test_rejects_invalid_or_duplicate_actions(self) -> None:
        for actions in (["A", "a"], ["A", "A"], ["A", "A1"]):
            with self.subTest(actions=actions):
                with self.assertRaisesRegex(ValueError, "invalid action enum"):
                    offered_actions(request_with_actions(actions), max_actions=700)

    def test_enforces_action_count_bounds(self) -> None:
        for actions, maximum in ((["A"], 700), (["A", "B", "C"], 2)):
            with self.subTest(actions=actions, maximum=maximum):
                with self.assertRaisesRegex(ValueError, "invalid action enum"):
                    offered_actions(request_with_actions(actions), max_actions=maximum)


if __name__ == "__main__":
    unittest.main()
