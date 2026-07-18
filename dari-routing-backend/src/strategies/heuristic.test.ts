import { expect, test } from "bun:test";

import {
  estimateInputTokens,
  rankModelsHeuristic,
  selectModelHeuristic,
} from "./heuristic";
import type {
  CandidateCostEstimate,
  ReasoningEffort,
  RouterEval,
  RoutingCandidate,
} from "../types";

const REQUEST = {
  messages: [{ role: "user", content: "choose wisely" }],
};

function candidate(
  model: string,
  reasoningEffort: ReasoningEffort = "medium",
): RoutingCandidate {
  return { model, reasoningEffort };
}

function cost(
  model: string,
  effort: ReasoningEffort,
  total: number,
): CandidateCostEstimate {
  return {
    model,
    reasoning_effort: effort,
    warm_tokens: 0,
    est_prompt_tokens: 1000,
    est_input_cost_usd: total / 2,
    output_cost_per_mtok: 10,
    pricing_known: true,
    fixed_turn_cost_estimate: {
      projected_turns: 4,
      output_tokens_per_turn: 1000,
      assumed_reasoning_effort: effort,
      total_cost_usd: total,
    },
  };
}

function evalCard(
  scores: RouterEval["scores"],
  id = "eval-1",
): RouterEval {
  return {
    id,
    name: "Quality",
    min_score: 0,
    max_score: 100,
    scores,
  };
}

const PRICES = {
  a: { input: 1, output: 1 },
  b: { input: 2, output: 2 },
  same: { input: 1, output: 1 },
};

test("selects the strongest exact model/thinking-level eval row", () => {
  const decision = selectModelHeuristic({
    request: REQUEST,
    candidates: [candidate("same", "medium"), candidate("same", "high")],
    evals: [
      evalCard([
        { model_id: "same", thinking_level: "medium", score: 60 },
        { model_id: "same", thinking_level: "high", score: 95 },
      ]),
    ],
    config: {
      performance_weight: 1,
      price_weight: 0,
      eval_weights: { "eval-1": 1 },
    },
    modelPrices: PRICES,
  });

  expect(decision).toMatchObject({
    selectedModel: "same",
    reasoningEffort: "high",
  });
});

test("ranks heuristic fallback models using the configured provider policy", () => {
  const args = {
    request: REQUEST,
    candidates: [
      candidate("openai/best"),
      candidate("openai/second"),
      candidate("anthropic/third"),
    ],
    evals: [
      evalCard([
        { model_id: "openai/best", score: 100 },
        { model_id: "openai/second", score: 90 },
        { model_id: "anthropic/third", score: 80 },
      ]),
    ],
    config: {
      performance_weight: 1,
      price_weight: 0,
      eval_weights: { "eval-1": 1 },
    },
    modelPrices: {},
    fallbackEnabled: true,
  };

  expect(
    rankModelsHeuristic({
      ...args,
      fallbackRequiresDifferentProvider: true,
    }).fallbackDecision?.selectedModel,
  ).toBe("anthropic/third");
  expect(
    rankModelsHeuristic({
      ...args,
      fallbackRequiresDifferentProvider: false,
    }).fallbackDecision?.selectedModel,
  ).toBe("openai/second");
});

test("falls back to a generic eval row for every level", () => {
  const decision = selectModelHeuristic({
    request: REQUEST,
    candidates: [candidate("a", "low"), candidate("b", "high")],
    evals: [
      evalCard([
        { model_id: "a", score: 90 },
        { model_id: "b", score: 50 },
      ]),
    ],
    config: {
      performance_weight: 1,
      price_weight: 0,
      eval_weights: { "eval-1": 1 },
    },
    modelPrices: PRICES,
  });

  expect(decision).toMatchObject({
    selectedModel: "a",
    reasoningEffort: "low",
  });
});

test("uses pair-specific fixed-turn cost estimates", () => {
  const decision = selectModelHeuristic({
    request: REQUEST,
    candidates: [candidate("same", "medium"), candidate("same", "high")],
    evals: [],
    config: { performance_weight: 0, price_weight: 1, eval_weights: {} },
    modelPrices: PRICES,
    costEstimates: [
      cost("same", "medium", 0.25),
      cost("same", "high", 1.5),
    ],
  });

  expect(decision).toMatchObject({
    selectedModel: "same",
    reasoningEffort: "medium",
  });
});

test("compares fixed-turn and fallback estimates in the same units", () => {
  const fallback: CandidateCostEstimate = {
    model: "b",
    reasoning_effort: "medium",
    warm_tokens: 0,
    est_prompt_tokens: 1000,
    est_input_cost_usd: 1,
    output_cost_per_mtok: 10,
    pricing_known: true,
    fixed_turn_cost_estimate: null,
  };
  const decision = selectModelHeuristic({
    request: REQUEST,
    candidates: [candidate("a"), candidate("b")],
    evals: [],
    config: { performance_weight: 0, price_weight: 1, eval_weights: {} },
    modelPrices: PRICES,
    costEstimates: [cost("a", "medium", 2), fallback],
  });

  expect(decision.selectedModel).toBe("b");
});

test("combines normalized performance and price weights", () => {
  const decision = selectModelHeuristic({
    request: REQUEST,
    candidates: [candidate("a"), candidate("b")],
    evals: [
      evalCard([
        { model_id: "a", thinking_level: "medium", score: 100 },
        { model_id: "b", thinking_level: "medium", score: 80 },
      ]),
    ],
    config: {
      performance_weight: 0.9,
      price_weight: 0.1,
      eval_weights: { "eval-1": 1 },
    },
    modelPrices: PRICES,
    costEstimates: [cost("a", "medium", 2), cost("b", "medium", 1)],
  });

  expect(decision.selectedModel).toBe("a");
});

test("missing eval rows score zero rather than inheriting another level", () => {
  const decision = selectModelHeuristic({
    request: REQUEST,
    candidates: [candidate("same", "low"), candidate("same", "high")],
    evals: [
      evalCard([
        { model_id: "same", thinking_level: "high", score: 100 },
      ]),
    ],
    config: {
      performance_weight: 1,
      price_weight: 0,
      eval_weights: { "eval-1": 1 },
    },
    modelPrices: PRICES,
  });

  expect(decision.reasoningEffort).toBe("high");
});

test("unknown prices do not look free", () => {
  const decision = selectModelHeuristic({
    request: REQUEST,
    candidates: [candidate("a"), candidate("unknown")],
    evals: [],
    config: { performance_weight: 0, price_weight: 1, eval_weights: {} },
    modelPrices: { a: { input: 1, output: 1 } },
  });

  expect(decision.selectedModel).toBe("a");
});

test("estimateInputTokens counts messages, tool calls, and tools", () => {
  expect(
    estimateInputTokens({
      messages: [
        {
          role: "assistant",
          content: "abcd",
          tool_calls: [{ id: "call-1" }],
        },
      ],
      tools: [{ type: "function", function: { name: "read" } }],
    }),
  ).toBeGreaterThan(1);
});
