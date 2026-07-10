// Candidate assembly for the custom rule strategy. The router is constrained
// to the models the user's rules (plus optional default) name: rules whose
// model is not currently routable are dropped, the surviving models are
// ordered by catalog price with the most expensive first, and cache-aware
// pruning removes fake-cheap switches before the selector prompt is built.
// Every drop is audited in decision_details.

import { MIN_SWITCH_SAVINGS_RATIO, pruneSwitchCandidates } from "../pruning/candidate_pruning";
import type { CandidatePruningAudit } from "../pruning/candidate_pruning";
import type {
  CandidateCostEstimate,
  CustomRouterConfig,
  CustomRouterRule,
  PreviousDecision,
  RouterModelPrice,
} from "../types";

export type CustomRuleAudit = {
  // Rules referencing models that are not routable for this request
  // (disabled, catalog-removed, or reasoning-incompatible).
  dropped_rules: CustomRouterRule[];
  // Legacy audit key retained for log compatibility; custom routers now fail
  // closed instead of falling back to unrelated enabled candidates.
  fallback_all_candidates: boolean;
  // No rule/default model was routable for this request.
  no_routable_rule_models: boolean;
  pruning: CandidatePruningAudit;
};

export type CustomRuleCandidates = {
  // Most expensive first, cache-aware pruned; what the selector may pick.
  candidateModels: string[];
  costEstimates: CandidateCostEstimate[];
  // Usable rules in candidate order; rules whose model was pruned as a
  // fake-cheap switch are excluded so the selector cannot match into them.
  rules: CustomRouterRule[];
  defaultModel: string | null;
  audit: CustomRuleAudit;
};

export function resolveCustomRuleCandidates(args: {
  config: CustomRouterConfig;
  candidateModels: string[];
  costEstimates: CandidateCostEstimate[];
  previousDecision?: PreviousDecision;
  modelPrices: Record<string, RouterModelPrice>;
}): CustomRuleCandidates {
  const routable = new Set(args.candidateModels);
  const usableRules = args.config.rules.filter((rule) => routable.has(rule.use));
  const droppedRules = args.config.rules.filter((rule) => !routable.has(rule.use));
  const defaultModel =
    typeof args.config.default === "string" && routable.has(args.config.default)
      ? args.config.default
      : null;

  const ruleModels = [
    ...new Set([...usableRules.map((rule) => rule.use), ...(defaultModel ? [defaultModel] : [])]),
  ];
  // Custom routing is fail-closed: a router configured with rules/defaults
  // must not silently route to unrelated enabled models when none of those
  // configured models is routable for this request.
  const noRoutableRuleModels = ruleModels.length === 0;
  const orderedModels = orderModelsByCostDesc(ruleModels, args.modelPrices);

  const pruning = pruneSwitchCandidates({
    candidateModels: orderedModels,
    costEstimates: reorderEstimates(args.costEstimates, orderedModels),
    previousDecision: args.previousDecision,
    minSwitchSavingsRatio: MIN_SWITCH_SAVINGS_RATIO,
  });

  const survivors = new Set(pruning.candidateModels);
  const orderIndex = new Map(pruning.candidateModels.map((model, index) => [model, index]));
  // Stable sort keeps the user's rule order for rules sharing a model.
  const orderedRules = usableRules
    .filter((rule) => survivors.has(rule.use))
    .sort((a, b) => (orderIndex.get(a.use) ?? 0) - (orderIndex.get(b.use) ?? 0));

  return {
    candidateModels: pruning.candidateModels,
    costEstimates: pruning.costEstimates,
    rules: orderedRules,
    defaultModel: defaultModel !== null && survivors.has(defaultModel) ? defaultModel : null,
    audit: {
      dropped_rules: droppedRules,
      fallback_all_candidates: false,
      no_routable_rule_models: noRoutableRuleModels,
      pruning: pruning.audit,
    },
  };
}

// Most expensive first, least expensive last. Output price ranks (it
// dominates agent-loop spend), input price breaks ties, unpriced models sink
// to the end; sort stability preserves the incoming order within ties.
export function orderModelsByCostDesc(
  models: string[],
  modelPrices: Record<string, RouterModelPrice>
): string[] {
  return [...models].sort((a, b) => {
    const priceA = usablePrice(modelPrices[a]);
    const priceB = usablePrice(modelPrices[b]);
    if (priceA === null && priceB === null) return 0;
    if (priceA === null) return 1;
    if (priceB === null) return -1;
    if (priceA.output !== priceB.output) return priceB.output - priceA.output;
    return priceB.input - priceA.input;
  });
}

function usablePrice(price: RouterModelPrice | undefined): RouterModelPrice | null {
  return price && Number.isFinite(price.input) && Number.isFinite(price.output) ? price : null;
}

function reorderEstimates(
  estimates: CandidateCostEstimate[],
  orderedModels: string[]
): CandidateCostEstimate[] {
  const byModel = new Map(estimates.map((estimate) => [estimate.model, estimate]));
  return orderedModels.flatMap((model) => {
    const estimate = byModel.get(model);
    return estimate ? [estimate] : [];
  });
}
