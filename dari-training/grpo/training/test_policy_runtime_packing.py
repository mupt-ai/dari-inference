import unittest

from policy_runtime import PreparedDecision, _pack_decision_chunks


def decision(tokens: int) -> PreparedDecision:
    return PreparedDecision(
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


class PackDecisionChunksTest(unittest.TestCase):
    def test_count_limit_without_budget(self) -> None:
        chunks = _pack_decision_chunks([decision(10)] * 5, max_count=2, token_budget=0)
        self.assertEqual([len(chunk) for chunk in chunks], [2, 2, 1])

    def test_token_budget_closes_chunks_before_count(self) -> None:
        ordered = [decision(3000), decision(3000), decision(8000), decision(8000)]
        chunks = _pack_decision_chunks(ordered, max_count=4, token_budget=9000)
        self.assertEqual([len(chunk) for chunk in chunks], [2, 1, 1])

    def test_oversized_decision_still_runs_alone(self) -> None:
        chunks = _pack_decision_chunks([decision(12000)], max_count=4, token_budget=9000)
        self.assertEqual([len(chunk) for chunk in chunks], [1])
        total = sum(len(chunk) for chunk in chunks)
        self.assertEqual(total, 1)

    def test_every_decision_is_packed_exactly_once(self) -> None:
        ordered = [decision(size) for size in (100, 200, 4000, 4500, 8100, 8100, 300)]
        chunks = _pack_decision_chunks(ordered, max_count=3, token_budget=9000)
        flattened = [d for chunk in chunks for d in chunk]
        self.assertEqual(len(flattened), len(ordered))
        for chunk in chunks:
            tokens = sum(len(d.prompt_ids) + len(d.completion_token_ids) for d in chunk)
            self.assertTrue(len(chunk) == 1 or tokens <= 9000)


if __name__ == "__main__":
    unittest.main()
