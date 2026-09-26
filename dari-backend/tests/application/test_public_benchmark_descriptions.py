import re

from agent_host.application.public_benchmark_evals.benchmarks.descriptions import (
    PUBLIC_BENCHMARK_DESCRIPTIONS,
)
from agent_host.application.public_benchmark_evals.benchmarks.registry import (
    PUBLIC_BENCHMARK_EVALS,
)


def test_every_public_eval_uses_a_dedicated_description() -> None:
    assert PUBLIC_BENCHMARK_DESCRIPTIONS.keys() == PUBLIC_BENCHMARK_EVALS.keys()
    assert len(set(PUBLIC_BENCHMARK_DESCRIPTIONS.values())) == len(
        PUBLIC_BENCHMARK_EVALS
    )
    for eval_id, config in PUBLIC_BENCHMARK_EVALS.items():
        assert config.description == PUBLIC_BENCHMARK_DESCRIPTIONS[eval_id]
        assert 150 <= len(config.description) <= 600
        assert "published overall accuracy field" not in config.description
        assert "published score as a percentage" not in config.description
        assert "…" not in config.description


def test_every_description_ends_by_saying_what_the_score_is() -> None:
    # The router policy reads raw scores against the description, so the last
    # sentence must say whether the score is an accuracy, an Elo, an index, or
    # otherwise.
    score_kind = re.compile(r"\b(score|index|Elo|rating)\b")
    for eval_id, description in PUBLIC_BENCHMARK_DESCRIPTIONS.items():
        last_sentence = description.rstrip(".").rsplit(". ", 1)[-1]
        assert score_kind.search(last_sentence), eval_id
