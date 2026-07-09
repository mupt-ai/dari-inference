// Cache-aware pruning of the SLM selector's candidate set. When the previous
// turn's model is still warm, a nominally cheaper model can be a fake-cheap
// switch: the cold start erases most of the sticker-price saving. Those
// candidates are removed before the selector prompt is built so the selector
// cannot pick them for cost reasons; every removal is audited in
// decision_details. Heuristic routers never prune — their scoring is already
// cache-aware.

import { decideCacheSwitch } from "./cache_switch_decision";
import type { CandidateCostEstimate, PreviousDecision } from "../types";

export const MIN_SWITCH_SAVINGS_RATIO = 0.1;

export type PrunedCandidate = {
  model: string;
  fixed_turn_cost_usd: number;
  savings_ratio: number;
};

export type CandidatePruningAudit = {
  min_switch_savings_ratio: number;
  incumbent_model: string | null;
  incumbent_fixed_turn_cost_usd: number | null;
  skip_reason: "no_previous_decision" | "incumbent_not_warm" | "incumbent_unpriced" | null;
  pruned_candidates: PrunedCandidate[];
};

export type CandidatePruning = {
  candidateModels: string[];
  costEstimates: CandidateCostEstimate[];
  audit: CandidatePruningAudit;
};

export function pruneSwitchCandidates(args: {
  candidateModels: string[];
  costEstimates: CandidateCostEstimate[];
  previousDecision?: PreviousDecision;
  minSwitchSavingsRatio: number;
}): CandidatePruning {
  // Pruning only makes sense against an incumbent that is genuinely cheap to
  // stay on: still selectable this turn, warm in the reasoning bucket it
  // would serve under, and priced well enough to project a fixed-turn cost.
  const incumbentModel = args.previousDecision?.model ?? null;
  const incumbent =
    incumbentModel !== null && args.candidateModels.includes(incumbentModel)
      ? args.costEstimates.find((estimate) => estimate.model === incumbentModel)
      : undefined;
  if (incumbent === undefined) return keepAll(args, incumbentModel, "no_previous_decision");
  if (incumbent.warm_tokens <= 0) return keepAll(args, incumbentModel, "incumbent_not_warm");
  const incumbentCost = incumbent.fixed_turn_cost_estimate?.total_cost_usd;
  const incumbentOutputPrice = incumbent.output_cost_per_mtok;
  if (incumbentCost === undefined || incumbentCost <= 0 || incumbentOutputPrice === null) {
    return keepAll(args, incumbentModel, "incumbent_unpriced");
  }

  const estimateByModel = new Map(args.costEstimates.map((estimate) => [estimate.model, estimate]));
  const prunedCandidates: PrunedCandidate[] = [];
  const survivors = args.candidateModels.filter((model) => {
    if (model === incumbentModel) return true;
    const estimate = estimateByModel.get(model);
    const decision = decideCacheSwitch({
      warmIncumbent: {
        fixedTurnCostUsd: incumbentCost,
        outputCostPerMtok: incumbentOutputPrice,
      },
      switchCandidate: {
        fixedTurnCostUsd: estimate?.fixed_turn_cost_estimate?.total_cost_usd ?? null,
        outputCostPerMtok: estimate?.output_cost_per_mtok ?? null,
      },
      minSwitchSavingsRatio: args.minSwitchSavingsRatio,
    });
    if (decision.action === "keep") return true;
    prunedCandidates.push({
      model,
      fixed_turn_cost_usd: decision.fixedTurnCostUsd,
      savings_ratio: decision.savingsRatio,
    });
    return false;
  });

  return {
    candidateModels: survivors,
    costEstimates: args.costEstimates.filter((estimate) => survivors.includes(estimate.model)),
    audit: {
      min_switch_savings_ratio: args.minSwitchSavingsRatio,
      incumbent_model: incumbentModel,
      incumbent_fixed_turn_cost_usd: incumbentCost,
      skip_reason: null,
      pruned_candidates: prunedCandidates,
    },
  };
}

function keepAll(
  args: {
    candidateModels: string[];
    costEstimates: CandidateCostEstimate[];
    minSwitchSavingsRatio: number;
  },
  incumbentModel: string | null,
  skipReason: NonNullable<CandidatePruningAudit["skip_reason"]>
): CandidatePruning {
  return {
    candidateModels: args.candidateModels,
    costEstimates: args.costEstimates,
    audit: {
      min_switch_savings_ratio: args.minSwitchSavingsRatio,
      incumbent_model: incumbentModel,
      incumbent_fixed_turn_cost_usd: null,
      skip_reason: skipReason,
      pruned_candidates: [],
    },
  };
}
