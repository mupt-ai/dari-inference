import { expect, test } from "bun:test";

import {
  orderCandidatesByCostDesc,
  resolveCustomRuleCandidates,
} from "./custom_rules";
import type {
  CandidateCostEstimate,
  CustomRouterConfig,
  ReasoningEffort,
  RoutingCandidate,
} from "../types";

function candidate(
  model: string,
  reasoningEffort: ReasoningEffort = "medium",
): RoutingCandidate {
  return { model, reasoningEffort };
}

function estimate(
  model: string,
  effort: ReasoningEffort,
  cost: number,
  warmTokens = 0,
  outputPrice = 10,
): CandidateCostEstimate {
  return {
    model,
    reasoning_effort: effort,
    warm_tokens: warmTokens,
    est_prompt_tokens: 1000,
    est_input_cost_usd: 0.01,
    output_cost_per_mtok: outputPrice,
    pricing_known: true,
    fixed_turn_cost_estimate: {
      projected_turns: 4,
      output_tokens_per_turn: 1000,
      assumed_reasoning_effort: effort,
      total_cost_usd: cost,
    },
  };
}

const CONFIG: CustomRouterConfig = {
  rules: [
    { when: "plan", use: "expensive", thinking_level: "high" },
    { when: "implement", use: "cheap", thinking_level: "medium" },
  ],
  default: "cheap",
  default_thinking_level: "off",
};

test("orders candidate pairs by model output price while preserving effort order", () => {
  expect(
    orderCandidatesByCostDesc(
      [
        candidate("cheap", "off"),
        candidate("expensive", "medium"),
        candidate("expensive", "high"),
      ],
      {
        cheap: { input: 1, output: 2 },
        expensive: { input: 3, output: 10 },
      },
    ),
  ).toEqual([
    candidate("expensive", "medium"),
    candidate("expensive", "high"),
    candidate("cheap", "off"),
  ]);
});

test("keeps exact rule/default pairs and drops unavailable levels", () => {
  const resolved = resolveCustomRuleCandidates({
    config: CONFIG,
    candidates: [
      candidate("expensive", "medium"),
      candidate("expensive", "high"),
      candidate("cheap", "off"),
    ],
    costEstimates: [
      estimate("expensive", "medium", 2),
      estimate("expensive", "high", 3),
      estimate("cheap", "off", 1),
    ],
    modelPrices: {
      expensive: { input: 3, output: 10 },
      cheap: { input: 1, output: 2 },
    },
  });

  expect(resolved.candidates).toEqual([
    candidate("expensive", "high"),
    candidate("cheap", "off"),
  ]);
  expect(resolved.rules).toEqual([
    { when: "plan", use: "expensive", thinking_level: "high" },
  ]);
  expect(resolved.defaultTarget).toEqual({
    model: "cheap",
    thinkingLevel: "off",
  });
  expect(resolved.audit.dropped_rules).toEqual([
    { when: "implement", use: "cheap", thinking_level: "medium" },
  ]);
});

test("omitted and null rule thinking levels include every enabled pair for the model", () => {
  const resolved = resolveCustomRuleCandidates({
    config: {
      rules: [
        { when: "legacy auto", use: "model" },
        { when: "explicit auto", use: "other", thinking_level: null },
      ],
      default: null,
    },
    candidates: [
      candidate("model", "low"),
      candidate("model", "high"),
      candidate("other", "medium"),
      candidate("unrelated", "off"),
    ],
    costEstimates: [
      estimate("model", "low", 1),
      estimate("model", "high", 2),
      estimate("other", "medium", 1.5),
      estimate("unrelated", "off", 0.5),
    ],
    modelPrices: {
      model: { input: 2, output: 10 },
      other: { input: 1, output: 5 },
      unrelated: { input: 0.5, output: 1 },
    },
  });

  expect(resolved.candidates).toEqual([
    candidate("model", "low"),
    candidate("model", "high"),
    candidate("other", "medium"),
  ]);
  expect(resolved.rules).toEqual([
    { when: "legacy auto", use: "model" },
    { when: "explicit auto", use: "other", thinking_level: null },
  ]);
  expect(resolved.audit.dropped_rules).toEqual([]);
});

test("Auto fallback includes every enabled pair for its model", () => {
  const resolved = resolveCustomRuleCandidates({
    config: {
      rules: [],
      default: "fallback",
      default_thinking_level: null,
    },
    candidates: [
      candidate("fallback", "off"),
      candidate("fallback", "high"),
      candidate("unrelated", "medium"),
    ],
    costEstimates: [
      estimate("fallback", "off", 1),
      estimate("fallback", "high", 2),
      estimate("unrelated", "medium", 0.5),
    ],
    modelPrices: {
      fallback: { input: 2, output: 10 },
      unrelated: { input: 1, output: 2 },
    },
  });

  expect(resolved.candidates).toEqual([
    candidate("fallback", "off"),
    candidate("fallback", "high"),
  ]);
  expect(resolved.defaultTarget).toEqual({
    model: "fallback",
    thinkingLevel: null,
  });
});

test("same model at the wrong thinking level is not routable for a rule", () => {
  const resolved = resolveCustomRuleCandidates({
    config: {
      rules: [{ when: "deep", use: "model", thinking_level: "high" }],
      default: null,
      default_thinking_level: null,
    },
    candidates: [candidate("model", "medium")],
    costEstimates: [estimate("model", "medium", 1)],
    modelPrices: { model: { input: 1, output: 2 } },
  });

  expect(resolved.candidates).toEqual([]);
  expect(resolved.rules).toEqual([]);
  expect(resolved.audit.no_routable_rule_models).toBe(true);
});

test("cache pruning uses exact previous pair and removes rules for pruned pairs", () => {
  const resolved = resolveCustomRuleCandidates({
    config: {
      rules: [
        { when: "stay", use: "warm", thinking_level: "high" },
        { when: "switch", use: "cold", thinking_level: "low" },
      ],
      default: "cold",
      default_thinking_level: "low",
    },
    candidates: [candidate("warm", "high"), candidate("cold", "low")],
    costEstimates: [
      estimate("warm", "high", 1, 1000, 20),
      estimate("cold", "low", 0.95, 0, 5),
    ],
    previousDecision: {
      model: "warm",
      reasoningEffort: "high",
      reason: "stay",
    },
    modelPrices: {
      warm: { input: 2, output: 20 },
      cold: { input: 1, output: 5 },
    },
  });

  expect(resolved.candidates).toEqual([candidate("warm", "high")]);
  expect(resolved.rules).toEqual([
    { when: "stay", use: "warm", thinking_level: "high" },
  ]);
  expect(resolved.defaultTarget).toBeNull();
  expect(resolved.audit.pruning.pruned_candidates).toMatchObject([
    { model: "cold", reasoning_effort: "low" },
  ]);
});

test("custom routing fails closed instead of adding unrelated candidates", () => {
  const resolved = resolveCustomRuleCandidates({
    config: CONFIG,
    candidates: [candidate("unrelated", "medium")],
    costEstimates: [estimate("unrelated", "medium", 1)],
    modelPrices: { unrelated: { input: 1, output: 1 } },
  });

  expect(resolved.candidates).toEqual([]);
  expect(resolved.audit.fallback_all_candidates).toBe(false);
  expect(resolved.audit.no_routable_rule_models).toBe(true);
});
