import { expect, test } from "bun:test";

import { estimateInputTokens, selectModelHeuristic } from "./heuristic";
import type {
  ChatCompletionRequest,
  HeuristicRouterConfig,
  ReasoningEffort,
  RouterEval,
} from "../types";

const sweBench: RouterEval = {
  id: "evl_swe",
  name: "SWE-bench Verified",
  min_score: 0,
  max_score: 100,
  source_kind: "user_upload",
  scores: [
    { model_id: "openai/gpt-5.5", score: 80 },
    { model_id: "openai/gpt-4.1-mini", score: 40 },
  ],
};

const judged: RouterEval = {
  id: "evl_judged",
  name: "Judged QA",
  min_score: 1,
  max_score: 5,
  source_kind: "user_upload",
  scores: [
    { model_id: "openai/gpt-5.5", score: 3 },
    { model_id: "openai/gpt-4.1-mini", score: 5 },
  ],
};

function config(overrides: Partial<HeuristicRouterConfig>): HeuristicRouterConfig {
  return {
    performance_weight: 1,
    price_weight: 0,
    eval_weights: {},
    ...overrides,
  };
}

function request(content: string, overrides: Partial<ChatCompletionRequest> = {}): ChatCompletionRequest {
  return { model: "dari/routing", messages: [{ role: "user", content }], ...overrides };
}

test("performance-only routing picks the best normalized weighted eval score", () => {
  const decision = selectModelHeuristic({
    request: request("hello"),
    candidateModels: ["openai/gpt-4.1-mini", "openai/gpt-5.5"],
    evals: [sweBench, judged],
    config: config({ eval_weights: { evl_swe: 0.8, evl_judged: 0.2 } }),
    modelPrices: {},
  });

  // gpt-5.5: 0.8*0.8 + 0.2*0.5 = 0.74; gpt-4.1-mini: 0.8*0.4 + 0.2*1.0 = 0.52
  expect(decision.selectedModel).toBe("openai/gpt-5.5");
  expect(decision.reason).toContain("Heuristic routing selected openai/gpt-5.5");
  expect(decision.reason).toContain("performance 0.740");
});

test("eval weights flip the decision when they favor the other scorecard", () => {
  const decision = selectModelHeuristic({
    request: request("hello"),
    candidateModels: ["openai/gpt-4.1-mini", "openai/gpt-5.5"],
    evals: [sweBench, judged],
    config: config({ eval_weights: { evl_swe: 0.1, evl_judged: 0.9 } }),
    modelPrices: {},
  });

  expect(decision.selectedModel).toBe("openai/gpt-4.1-mini");
});

test("out-of-range eval scores are clamped to the score range", () => {
  const decision = selectModelHeuristic({
    request: request("hello"),
    candidateModels: ["openai/gpt-5.5", "openai/gpt-4.1-mini"],
    evals: [
      {
        ...sweBench,
        scores: [
          { model_id: "openai/gpt-5.5", score: 250 },
          { model_id: "openai/gpt-4.1-mini", score: -50 },
        ],
      },
    ],
    config: config({ eval_weights: { evl_swe: 1 } }),
    modelPrices: {},
  });

  expect(decision.selectedModel).toBe("openai/gpt-5.5");
  expect(decision.reason).toContain("performance 1.000");
});

test("candidates missing an eval score are treated as the lowest score", () => {
  const decision = selectModelHeuristic({
    request: request("hello"),
    candidateModels: ["anthropic/claude-haiku-4-5", "openai/gpt-4.1-mini"],
    evals: [sweBench],
    config: config({ eval_weights: { evl_swe: 1 } }),
    modelPrices: {},
  });

  expect(decision.selectedModel).toBe("openai/gpt-4.1-mini");
});

test("performance routing prefers matching thinking-level eval scores with generic fallback", () => {
  const decision = selectModelHeuristic({
    request: request("hello"),
    candidateModels: ["openai/gpt-4.1-mini", "openai/gpt-5.5"],
    evals: [
      {
        id: "evl_reasoning",
        name: "Reasoning Bench",
        min_score: 0,
        max_score: 100,
        source_kind: "user_upload",
        scores: [
          { model_id: "openai/gpt-5.5", score: 20 },
          { model_id: "openai/gpt-5.5", score: 90, thinking_level: "high" },
          { model_id: "openai/gpt-4.1-mini", score: 80 },
        ],
      },
    ],
    config: config({ eval_weights: { evl_reasoning: 1 } }),
    modelPrices: {},
    reasoningEffortByModel: new Map<string, ReasoningEffort | undefined>([
      ["openai/gpt-5.5", "high"],
      ["openai/gpt-4.1-mini", "high"],
    ]),
  });

  expect(decision.selectedModel).toBe("openai/gpt-5.5");
  expect(decision.reason).toContain("performance 0.900");
});

test("price-only routing picks the cheapest estimated request cost", () => {
  const decision = selectModelHeuristic({
    request: request("hello"),
    candidateModels: ["openai/gpt-5.5", "openai/gpt-4.1-mini"],
    evals: [],
    config: config({ performance_weight: 0, price_weight: 1 }),
    modelPrices: {
      "openai/gpt-5.5": { input: 5, output: 30 },
      "openai/gpt-4.1-mini": { input: 0.4, output: 1.6 },
    },
  });

  expect(decision.selectedModel).toBe("openai/gpt-4.1-mini");
  expect(decision.reason).toContain("price 1.000");
});

test("input tokens counted at request time change the route", () => {
  const modelPrices = {
    "openai/cheap-input": { input: 1, output: 20 },
    "openai/cheap-output": { input: 10, output: 2 },
  };
  const priceOnly = config({ performance_weight: 0, price_weight: 1 });
  // 40k chars ~ 10k input tokens dwarf the output budget, so input price wins.
  const longPrompt = selectModelHeuristic({
    request: request("x".repeat(40_000), { max_tokens: 100 }),
    candidateModels: ["openai/cheap-input", "openai/cheap-output"],
    evals: [],
    config: priceOnly,
    modelPrices,
  });
  // A tiny prompt with a large output budget makes output price dominate.
  const shortPrompt = selectModelHeuristic({
    request: request("hi", { max_tokens: 8_000 }),
    candidateModels: ["openai/cheap-input", "openai/cheap-output"],
    evals: [],
    config: priceOnly,
    modelPrices,
  });

  expect(longPrompt.selectedModel).toBe("openai/cheap-input");
  expect(shortPrompt.selectedModel).toBe("openai/cheap-output");
});

test("the reason reports the input tokens counted at request time", () => {
  const decision = selectModelHeuristic({
    request: request("x".repeat(400)),
    candidateModels: ["openai/gpt-4.1-mini"],
    evals: [],
    config: config({ performance_weight: 0, price_weight: 1 }),
    modelPrices: { "openai/gpt-4.1-mini": { input: 0.4, output: 1.6 } },
  });

  expect(decision.reason).toContain("100 input tokens counted at request time");
});

test("estimateInputTokens covers text parts, tool calls, and tool definitions", () => {
  const tokens = estimateInputTokens({
    messages: [
      { role: "user", content: [{ type: "text", text: "abcd" }, { type: "image_url", image_url: { url: "data:image/png;base64,xxxx" } }] },
      { role: "assistant", tool_calls: [{ id: "call_1", function: { name: "run" } }] },
      { role: "user", content: "efgh" },
    ],
    tools: [{ type: "function", function: { name: "run" } }],
  });

  const expectedChars =
    4 +
    JSON.stringify([{ id: "call_1", function: { name: "run" } }]).length +
    4 +
    JSON.stringify([{ type: "function", function: { name: "run" } }]).length;
  expect(tokens).toBe(Math.ceil(expectedChars / 4));
});

test("unknown prices are never treated as free", () => {
  const decision = selectModelHeuristic({
    request: request("hello"),
    candidateModels: ["openai/gpt-unpriced", "openai/gpt-4.1-mini"],
    evals: [],
    config: config({ performance_weight: 0, price_weight: 1 }),
    modelPrices: { "openai/gpt-4.1-mini": { input: 0.4, output: 1.6 } },
  });

  expect(decision.selectedModel).toBe("openai/gpt-4.1-mini");
});

test("performance and price are blended by the top-level weights", () => {
  const decision = selectModelHeuristic({
    request: request("hello"),
    candidateModels: ["openai/gpt-5.5", "openai/gpt-4.1-mini"],
    evals: [sweBench],
    config: config({
      performance_weight: 0.3,
      price_weight: 0.7,
      eval_weights: { evl_swe: 1 },
    }),
    modelPrices: {
      "openai/gpt-5.5": { input: 5, output: 30 },
      "openai/gpt-4.1-mini": { input: 0.4, output: 1.6 },
    },
  });

  // gpt-5.5: 0.3*0.8 + 0.7*0 = 0.24; gpt-4.1-mini: 0.3*0.4 + 0.7*1 = 0.82
  expect(decision.selectedModel).toBe("openai/gpt-4.1-mini");
});

test("weights that do not sum to 1 are renormalized defensively", () => {
  const decision = selectModelHeuristic({
    request: request("hello"),
    candidateModels: ["openai/gpt-5.5", "openai/gpt-4.1-mini"],
    evals: [sweBench],
    config: config({
      performance_weight: 3,
      price_weight: 7,
      eval_weights: { evl_swe: 4 },
    }),
    modelPrices: {
      "openai/gpt-5.5": { input: 5, output: 30 },
      "openai/gpt-4.1-mini": { input: 0.4, output: 1.6 },
    },
  });

  expect(decision.selectedModel).toBe("openai/gpt-4.1-mini");
});

test("evals with an invalid score range are ignored", () => {
  const decision = selectModelHeuristic({
    request: request("hello"),
    candidateModels: ["openai/gpt-5.5", "openai/gpt-4.1-mini"],
    evals: [
      { ...sweBench, min_score: 100, max_score: 100 },
      judged,
    ],
    config: config({ eval_weights: { evl_swe: 0.9, evl_judged: 0.1 } }),
    modelPrices: {},
  });

  expect(decision.selectedModel).toBe("openai/gpt-4.1-mini");
});

test("ties break deterministically toward the first enabled model", () => {
  const decision = selectModelHeuristic({
    request: request("hello"),
    candidateModels: ["openai/gpt-5.5", "openai/gpt-4.1-mini"],
    evals: [],
    config: config({ performance_weight: 0, price_weight: 1 }),
    modelPrices: {
      "openai/gpt-5.5": { input: 1, output: 1 },
      "openai/gpt-4.1-mini": { input: 1, output: 1 },
    },
  });

  expect(decision.selectedModel).toBe("openai/gpt-5.5");
});
