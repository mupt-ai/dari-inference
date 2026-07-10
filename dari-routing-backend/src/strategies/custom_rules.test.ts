import { expect, test } from "bun:test";

import { orderModelsByCostDesc, resolveCustomRuleCandidates } from "./custom_rules";
import type { CandidateCostEstimate, RouterModelPrice } from "../types";

const PRICES: Record<string, RouterModelPrice> = {
  "anthropic/claude-fable-5": { input: 15, output: 75 },
  "openai/gpt-5.5": { input: 5, output: 30 },
  "openai/gpt-4.1-mini": { input: 0.4, output: 1.6 },
  "fireworks/deepseek-v4-flash": { input: 0.14, output: 0.28 },
};

function estimate(args: {
  model: string;
  warmTokens?: number;
  outputCostPerMtok?: number | null;
  fixedTurnTotal?: number | null;
}): CandidateCostEstimate {
  const fixedTurnTotal = args.fixedTurnTotal ?? null;
  return {
    model: args.model,
    warm_tokens: args.warmTokens ?? 0,
    est_prompt_tokens: 2500,
    est_input_cost_usd: 0.001,
    output_cost_per_mtok: args.outputCostPerMtok === undefined ? 10 : args.outputCostPerMtok,
    pricing_known: true,
    fixed_turn_cost_estimate:
      fixedTurnTotal === null
        ? null
        : {
            projected_turns: 10,
            output_tokens_per_turn: 2500,
            assumed_reasoning_effort: "medium",
            total_cost_usd: fixedTurnTotal,
          },
  };
}

test("orders models by output price, most expensive first, unpriced last", () => {
  expect(
    orderModelsByCostDesc(
      [
        "fireworks/deepseek-v4-flash",
        "acme/unpriced",
        "openai/gpt-5.5",
        "anthropic/claude-fable-5",
      ],
      PRICES
    )
  ).toEqual([
    "anthropic/claude-fable-5",
    "openai/gpt-5.5",
    "fireworks/deepseek-v4-flash",
    "acme/unpriced",
  ]);
});

test("ties on output price break on input price and then keep incoming order", () => {
  expect(
    orderModelsByCostDesc(["b/cheap-input", "a/pricier-input", "c/same-as-b"], {
      "b/cheap-input": { input: 1, output: 10 },
      "a/pricier-input": { input: 3, output: 10 },
      "c/same-as-b": { input: 1, output: 10 },
    })
  ).toEqual(["a/pricier-input", "b/cheap-input", "c/same-as-b"]);
});

test("restricts candidates to rule models plus default, ordered by cost", () => {
  const resolved = resolveCustomRuleCandidates({
    config: {
      rules: [
        { when: "implementation", use: "openai/gpt-5.5" },
        { when: "planning and architecture", use: "anthropic/claude-fable-5" },
      ],
      default: "fireworks/deepseek-v4-flash",
    },
    candidateModels: [
      "openai/gpt-4.1-mini",
      "openai/gpt-5.5",
      "anthropic/claude-fable-5",
      "fireworks/deepseek-v4-flash",
    ],
    costEstimates: [
      estimate({ model: "openai/gpt-5.5" }),
      estimate({ model: "anthropic/claude-fable-5" }),
      estimate({ model: "fireworks/deepseek-v4-flash" }),
    ],
    modelPrices: PRICES,
  });

  // Most expensive first, least expensive last; gpt-4.1-mini is enabled but
  // unreferenced by any rule so it is not a candidate.
  expect(resolved.candidateModels).toEqual([
    "anthropic/claude-fable-5",
    "openai/gpt-5.5",
    "fireworks/deepseek-v4-flash",
  ]);
  expect(resolved.costEstimates.map((item) => item.model)).toEqual(resolved.candidateModels);
  expect(resolved.rules).toEqual([
    { when: "planning and architecture", use: "anthropic/claude-fable-5" },
    { when: "implementation", use: "openai/gpt-5.5" },
  ]);
  expect(resolved.defaultModel).toBe("fireworks/deepseek-v4-flash");
  expect(resolved.audit.dropped_rules).toEqual([]);
  expect(resolved.audit.fallback_all_candidates).toBe(false);
  expect(resolved.audit.pruning.skip_reason).toBe("no_previous_decision");
});

test("drops rules whose model is not routable and audits them", () => {
  const resolved = resolveCustomRuleCandidates({
    config: {
      rules: [
        { when: "planning", use: "anthropic/claude-fable-5" },
        { when: "implementation", use: "openai/gone-from-catalog" },
      ],
    },
    candidateModels: ["anthropic/claude-fable-5", "openai/gpt-4.1-mini"],
    costEstimates: [estimate({ model: "anthropic/claude-fable-5" })],
    modelPrices: PRICES,
  });

  expect(resolved.candidateModels).toEqual(["anthropic/claude-fable-5"]);
  expect(resolved.rules).toEqual([{ when: "planning", use: "anthropic/claude-fable-5" }]);
  expect(resolved.audit.dropped_rules).toEqual([
    { when: "implementation", use: "openai/gone-from-catalog" },
  ]);
  expect(resolved.audit.fallback_all_candidates).toBe(false);
});

test("fails closed when no rule model is routable", () => {
  const resolved = resolveCustomRuleCandidates({
    config: {
      rules: [{ when: "planning", use: "openai/gone-from-catalog" }],
    },
    candidateModels: ["openai/gpt-4.1-mini", "openai/gpt-5.5"],
    costEstimates: [
      estimate({ model: "openai/gpt-4.1-mini" }),
      estimate({ model: "openai/gpt-5.5" }),
    ],
    modelPrices: PRICES,
  });

  expect(resolved.candidateModels).toEqual([]);
  expect(resolved.costEstimates).toEqual([]);
  expect(resolved.rules).toEqual([]);
  expect(resolved.defaultModel).toBeNull();
  expect(resolved.audit.fallback_all_candidates).toBe(false);
  expect(resolved.audit.no_routable_rule_models).toBe(true);
  expect(resolved.audit.dropped_rules).toEqual([
    { when: "planning", use: "openai/gone-from-catalog" },
  ]);
});

test("cache-aware pruning removes fake-cheap rule switches and their rules", () => {
  const resolved = resolveCustomRuleCandidates({
    config: {
      rules: [
        { when: "planning", use: "anthropic/claude-fable-5" },
        { when: "implementation", use: "openai/gpt-5.5" },
      ],
      default: "openai/gpt-5.5",
    },
    candidateModels: ["anthropic/claude-fable-5", "openai/gpt-5.5"],
    costEstimates: [
      estimate({
        model: "anthropic/claude-fable-5",
        warmTokens: 2000,
        outputCostPerMtok: 75,
        fixedTurnTotal: 1.0,
      }),
      // Nominally cheaper, but the cold start erases the saving: below the
      // 10% threshold, so it is a fake-cheap switch.
      estimate({ model: "openai/gpt-5.5", outputCostPerMtok: 30, fixedTurnTotal: 0.95 }),
    ],
    previousDecision: { model: "anthropic/claude-fable-5", reason: "prior planning turn" },
    modelPrices: PRICES,
  });

  expect(resolved.candidateModels).toEqual(["anthropic/claude-fable-5"]);
  expect(resolved.rules).toEqual([{ when: "planning", use: "anthropic/claude-fable-5" }]);
  expect(resolved.defaultModel).toBeNull();
  expect(resolved.audit.pruning.pruned_candidates).toEqual([
    { model: "openai/gpt-5.5", fixed_turn_cost_usd: 0.95, savings_ratio: expect.closeTo(0.05) },
  ]);
});

test("switches that clear the savings threshold keep their rules", () => {
  const resolved = resolveCustomRuleCandidates({
    config: {
      rules: [
        { when: "planning", use: "anthropic/claude-fable-5" },
        { when: "implementation", use: "openai/gpt-5.5" },
      ],
    },
    candidateModels: ["anthropic/claude-fable-5", "openai/gpt-5.5"],
    costEstimates: [
      estimate({
        model: "anthropic/claude-fable-5",
        warmTokens: 2000,
        outputCostPerMtok: 75,
        fixedTurnTotal: 1.0,
      }),
      estimate({ model: "openai/gpt-5.5", outputCostPerMtok: 30, fixedTurnTotal: 0.5 }),
    ],
    previousDecision: { model: "anthropic/claude-fable-5", reason: "prior planning turn" },
    modelPrices: PRICES,
  });

  expect(resolved.candidateModels).toEqual(["anthropic/claude-fable-5", "openai/gpt-5.5"]);
  expect(resolved.rules).toHaveLength(2);
  expect(resolved.audit.pruning.pruned_candidates).toEqual([]);
});
