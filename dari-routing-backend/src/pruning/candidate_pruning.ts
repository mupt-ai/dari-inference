// Cache-aware pruning for selector-based routing strategies. When the previous
// model/thinking-level pair is still warm, a nominally cheaper pair can be a
// fake-cheap switch: the cold start erases most of the sticker-price saving.
// Heuristic routers do not call this because their scoring is already cache-aware.

import { decideCacheSwitch } from "./cache_switch_decision";
import {
  routingCandidateKey,
  type CandidateCostEstimate,
  type PreviousDecision,
  type ReasoningEffort,
  type RoutingCandidate,
} from "../types";

export const MIN_SWITCH_SAVINGS_RATIO = 0.1;

type PrunedCandidate = {
  model: string;
  reasoning_effort: ReasoningEffort;
  fixed_turn_cost_usd: number;
  savings_ratio: number;
};

export type CandidatePruningAudit = {
  min_switch_savings_ratio: number;
  incumbent_model: string | null;
  incumbent_reasoning_effort: ReasoningEffort | null;
  incumbent_fixed_turn_cost_usd: number | null;
  skip_reason:
    | "no_previous_decision"
    | "incumbent_not_warm"
    | "incumbent_unpriced"
    | null;
  pruned_candidates: PrunedCandidate[];
};

export type CandidatePruning = {
  candidates: RoutingCandidate[];
  costEstimates: CandidateCostEstimate[];
  audit: CandidatePruningAudit;
};

export function pruneSwitchCandidates(args: {
  candidates: RoutingCandidate[];
  costEstimates: CandidateCostEstimate[];
  previousDecision?: PreviousDecision;
  minSwitchSavingsRatio: number;
}): CandidatePruning {
  const incumbentCandidate = args.previousDecision
    ? {
        model: args.previousDecision.model,
        reasoningEffort: args.previousDecision.reasoningEffort,
      }
    : null;
  const candidateKeys = new Set(args.candidates.map(routingCandidateKey));
  const incumbentKey = incumbentCandidate
    ? routingCandidateKey(incumbentCandidate)
    : null;
  const estimateByKey = new Map(
    args.costEstimates.map((estimate) => [
      routingCandidateKey({
        model: estimate.model,
        reasoningEffort: estimate.reasoning_effort,
      }),
      estimate,
    ]),
  );
  const incumbent = incumbentKey && candidateKeys.has(incumbentKey)
    ? estimateByKey.get(incumbentKey)
    : undefined;
  if (!incumbent) {
    return keepAll(args, incumbentCandidate, "no_previous_decision");
  }
  if (incumbent.warm_tokens <= 0) {
    return keepAll(args, incumbentCandidate, "incumbent_not_warm");
  }
  const incumbentCost = incumbent.fixed_turn_cost_estimate?.total_cost_usd;
  const incumbentOutputPrice = incumbent.output_cost_per_mtok;
  if (
    incumbentCost === undefined ||
    incumbentCost <= 0 ||
    incumbentOutputPrice === null
  ) {
    return keepAll(args, incumbentCandidate, "incumbent_unpriced");
  }

  const prunedCandidates: PrunedCandidate[] = [];
  const survivors = args.candidates.filter((candidate) => {
    const key = routingCandidateKey(candidate);
    if (key === incumbentKey) return true;
    const estimate = estimateByKey.get(key);
    const decision = decideCacheSwitch({
      warmIncumbent: {
        fixedTurnCostUsd: incumbentCost,
        outputCostPerMtok: incumbentOutputPrice,
      },
      switchCandidate: {
        fixedTurnCostUsd:
          estimate?.fixed_turn_cost_estimate?.total_cost_usd ?? null,
        outputCostPerMtok: estimate?.output_cost_per_mtok ?? null,
      },
      minSwitchSavingsRatio: args.minSwitchSavingsRatio,
    });
    if (decision.action === "keep") return true;
    prunedCandidates.push({
      model: candidate.model,
      reasoning_effort: candidate.reasoningEffort,
      fixed_turn_cost_usd: decision.fixedTurnCostUsd,
      savings_ratio: decision.savingsRatio,
    });
    return false;
  });
  const survivorKeys = new Set(survivors.map(routingCandidateKey));

  return {
    candidates: survivors,
    costEstimates: args.costEstimates.filter((estimate) =>
      survivorKeys.has(
        routingCandidateKey({
          model: estimate.model,
          reasoningEffort: estimate.reasoning_effort,
        }),
      )
    ),
    audit: {
      min_switch_savings_ratio: args.minSwitchSavingsRatio,
      incumbent_model: incumbentCandidate?.model ?? null,
      incumbent_reasoning_effort: incumbentCandidate?.reasoningEffort ?? null,
      incumbent_fixed_turn_cost_usd: incumbentCost,
      skip_reason: null,
      pruned_candidates: prunedCandidates,
    },
  };
}

function keepAll(
  args: {
    candidates: RoutingCandidate[];
    costEstimates: CandidateCostEstimate[];
    minSwitchSavingsRatio: number;
  },
  incumbent: RoutingCandidate | null,
  skipReason: NonNullable<CandidatePruningAudit["skip_reason"]>,
): CandidatePruning {
  return {
    candidates: args.candidates,
    costEstimates: args.costEstimates,
    audit: {
      min_switch_savings_ratio: args.minSwitchSavingsRatio,
      incumbent_model: incumbent?.model ?? null,
      incumbent_reasoning_effort: incumbent?.reasoningEffort ?? null,
      incumbent_fixed_turn_cost_usd: null,
      skip_reason: skipReason,
      pruned_candidates: [],
    },
  };
}
