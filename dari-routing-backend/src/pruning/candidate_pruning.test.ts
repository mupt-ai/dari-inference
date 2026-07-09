import { expect, test } from "bun:test";

import { MIN_SWITCH_SAVINGS_RATIO, pruneSwitchCandidates } from "./candidate_pruning";
import type { CandidateCostEstimate } from "../types";

function estimate(args: {
  model: string;
  cacheState?: "warm" | "cold";
  warmTokens?: number;
  outputCostPerMtok?: number | null;
  fixedTurnTotal?: number | null;
}): CandidateCostEstimate {
  const fixedTurnTotal = args.fixedTurnTotal ?? null;
  const warmTokens = args.warmTokens ?? (args.cacheState === "warm" ? 2000 : 0);
  return {
    model: args.model,
    warm_tokens: warmTokens,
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

const incumbent = estimate({
  model: "openai/gpt-5.5",
  cacheState: "warm",
  outputCostPerMtok: 14,
  fixedTurnTotal: 1.0,
});

test("prunes a cheaper-tier cold switch that saves at most the threshold", () => {
  const coldSwitch = estimate({ model: "fireworks/qwen", outputCostPerMtok: 4.4, fixedTurnTotal: 0.95 });
  const result = pruneSwitchCandidates({
    candidateModels: ["openai/gpt-5.5", "fireworks/qwen"],
    costEstimates: [incumbent, coldSwitch],
    previousDecision: { model: "openai/gpt-5.5", reason: "prior turn" },
    minSwitchSavingsRatio: MIN_SWITCH_SAVINGS_RATIO,
  });

  expect(result.candidateModels).toEqual(["openai/gpt-5.5"]);
  expect(result.costEstimates.map((item) => item.model)).toEqual(["openai/gpt-5.5"]);
  expect(result.audit).toEqual({
    min_switch_savings_ratio: 0.1,
    incumbent_model: "openai/gpt-5.5",
    incumbent_fixed_turn_cost_usd: 1.0,
    skip_reason: null,
    pruned_candidates: [
      { model: "fireworks/qwen", fixed_turn_cost_usd: 0.95, savings_ratio: expect.closeTo(0.05) },
    ],
  });
});

test("savings exactly at the threshold are still pruned; the saving must exceed it", () => {
  const coldSwitch = estimate({ model: "fireworks/qwen", outputCostPerMtok: 4.4, fixedTurnTotal: 0.9 });
  const result = pruneSwitchCandidates({
    candidateModels: ["openai/gpt-5.5", "fireworks/qwen"],
    costEstimates: [incumbent, coldSwitch],
    previousDecision: { model: "openai/gpt-5.5", reason: "prior turn" },
    minSwitchSavingsRatio: MIN_SWITCH_SAVINGS_RATIO,
  });

  expect(result.candidateModels).toEqual(["openai/gpt-5.5"]);
});

test("keeps a switch that saves more than the threshold", () => {
  const coldSwitch = estimate({ model: "fireworks/qwen", outputCostPerMtok: 4.4, fixedTurnTotal: 0.8 });
  const result = pruneSwitchCandidates({
    candidateModels: ["openai/gpt-5.5", "fireworks/qwen"],
    costEstimates: [incumbent, coldSwitch],
    previousDecision: { model: "openai/gpt-5.5", reason: "prior turn" },
    minSwitchSavingsRatio: MIN_SWITCH_SAVINGS_RATIO,
  });

  expect(result.candidateModels).toEqual(["openai/gpt-5.5", "fireworks/qwen"]);
  expect(result.audit.skip_reason).toBeNull();
  expect(result.audit.pruned_candidates).toEqual([]);
});

test("never prunes candidates priced at or above the incumbent's output tier", () => {
  // A pricier model with negative savings is a potential capability upgrade,
  // not a fake-cheap cost switch.
  const upgrade = estimate({ model: "anthropic/claude-opus", outputCostPerMtok: 150, fixedTurnTotal: 8.0 });
  const sameTier = estimate({ model: "openai/gpt-5.5-alt", outputCostPerMtok: 14, fixedTurnTotal: 1.05 });
  const result = pruneSwitchCandidates({
    candidateModels: ["openai/gpt-5.5", "anthropic/claude-opus", "openai/gpt-5.5-alt"],
    costEstimates: [incumbent, upgrade, sameTier],
    previousDecision: { model: "openai/gpt-5.5", reason: "prior turn" },
    minSwitchSavingsRatio: MIN_SWITCH_SAVINGS_RATIO,
  });

  expect(result.candidateModels).toEqual(["openai/gpt-5.5", "anthropic/claude-opus", "openai/gpt-5.5-alt"]);
});

test("keeps candidates without fixed-turn estimates or output pricing", () => {
  const unpriced = estimate({ model: "fireworks/custom", outputCostPerMtok: null, fixedTurnTotal: null });
  const noFixedTurn = estimate({ model: "other/cheap", outputCostPerMtok: 1, fixedTurnTotal: null });
  const result = pruneSwitchCandidates({
    candidateModels: ["openai/gpt-5.5", "fireworks/custom", "other/cheap"],
    costEstimates: [incumbent, unpriced, noFixedTurn],
    previousDecision: { model: "openai/gpt-5.5", reason: "prior turn" },
    minSwitchSavingsRatio: MIN_SWITCH_SAVINGS_RATIO,
  });

  expect(result.candidateModels).toEqual(["openai/gpt-5.5", "fireworks/custom", "other/cheap"]);
});

test("no pruning without a previous decision", () => {
  const coldSwitch = estimate({ model: "fireworks/qwen", outputCostPerMtok: 4.4, fixedTurnTotal: 0.95 });
  const result = pruneSwitchCandidates({
    candidateModels: ["openai/gpt-5.5", "fireworks/qwen"],
    costEstimates: [incumbent, coldSwitch],
    minSwitchSavingsRatio: MIN_SWITCH_SAVINGS_RATIO,
  });

  expect(result.candidateModels).toEqual(["openai/gpt-5.5", "fireworks/qwen"]);
  expect(result.audit.skip_reason).toBe("no_previous_decision");
});

test("no pruning when the previous model is no longer a candidate", () => {
  const coldSwitch = estimate({ model: "fireworks/qwen", outputCostPerMtok: 4.4, fixedTurnTotal: 0.95 });
  const result = pruneSwitchCandidates({
    candidateModels: ["fireworks/qwen"],
    costEstimates: [coldSwitch],
    previousDecision: { model: "openai/gpt-5.5", reason: "prior turn" },
    minSwitchSavingsRatio: MIN_SWITCH_SAVINGS_RATIO,
  });

  expect(result.candidateModels).toEqual(["fireworks/qwen"]);
  expect(result.audit.skip_reason).toBe("no_previous_decision");
});

test("no pruning when the incumbent has no warm tokens", () => {
  const coldIncumbent = estimate({
    model: "openai/gpt-5.5",
    warmTokens: 0,
    outputCostPerMtok: 14,
    fixedTurnTotal: 1.0,
  });
  const coldSwitch = estimate({ model: "fireworks/qwen", outputCostPerMtok: 4.4, fixedTurnTotal: 0.95 });
  const result = pruneSwitchCandidates({
    candidateModels: ["openai/gpt-5.5", "fireworks/qwen"],
    costEstimates: [coldIncumbent, coldSwitch],
    previousDecision: { model: "openai/gpt-5.5", reason: "prior turn" },
    minSwitchSavingsRatio: MIN_SWITCH_SAVINGS_RATIO,
  });

  expect(result.candidateModels).toEqual(["openai/gpt-5.5", "fireworks/qwen"]);
  expect(result.audit.skip_reason).toBe("incumbent_not_warm");
});

test("no pruning when the incumbent has no fixed-turn estimate", () => {
  const unpricedIncumbent = estimate({
    model: "openai/gpt-5.5",
    cacheState: "warm",
    outputCostPerMtok: null,
    fixedTurnTotal: null,
  });
  const coldSwitch = estimate({ model: "fireworks/qwen", outputCostPerMtok: 4.4, fixedTurnTotal: 0.95 });
  const result = pruneSwitchCandidates({
    candidateModels: ["openai/gpt-5.5", "fireworks/qwen"],
    costEstimates: [unpricedIncumbent, coldSwitch],
    previousDecision: { model: "openai/gpt-5.5", reason: "prior turn" },
    minSwitchSavingsRatio: MIN_SWITCH_SAVINGS_RATIO,
  });

  expect(result.candidateModels).toEqual(["openai/gpt-5.5", "fireworks/qwen"]);
  expect(result.audit.skip_reason).toBe("incumbent_unpriced");
});
