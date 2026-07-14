// Candidate assembly for the custom rule strategy. Rules target an enabled
// model and may either pin one thinking level or let the router choose among
// that model's enabled levels automatically.

import {
  MIN_SWITCH_SAVINGS_RATIO,
  pruneSwitchCandidates,
  type CandidatePruningAudit,
} from "../pruning/candidate_pruning";
import {
  routingCandidateKey,
  type CandidateCostEstimate,
  type CustomRouterConfig,
  type CustomRouterRule,
  type PreviousDecision,
  type ReasoningEffort,
  type RouterModelPrice,
  type RoutingCandidate,
} from "../types";

type CustomRuleAudit = {
  dropped_rules: CustomRouterRule[];
  fallback_all_candidates: boolean;
  no_routable_rule_models: boolean;
  pruning: CandidatePruningAudit;
};

export type CustomDefaultTarget = {
  model: string;
  thinkingLevel: ReasoningEffort | null;
};

export type CustomRuleCandidates = {
  candidates: RoutingCandidate[];
  costEstimates: CandidateCostEstimate[];
  rules: CustomRouterRule[];
  defaultTarget: CustomDefaultTarget | null;
  audit: CustomRuleAudit;
};

export function resolveCustomRuleCandidates(args: {
  config: CustomRouterConfig;
  candidates: RoutingCandidate[];
  costEstimates: CandidateCostEstimate[];
  previousDecision?: PreviousDecision;
  modelPrices: Record<string, RouterModelPrice>;
}): CustomRuleCandidates {
  const candidatesForTarget = (
    model: string,
    thinkingLevel: ReasoningEffort | null | undefined,
  ): RoutingCandidate[] =>
    args.candidates.filter(
      (candidate) =>
        candidate.model === model &&
        (thinkingLevel == null || candidate.reasoningEffort === thinkingLevel),
    );
  const candidatesForRule = (rule: CustomRouterRule): RoutingCandidate[] =>
    candidatesForTarget(rule.use, rule.thinking_level);

  const usableRules = args.config.rules.filter(
    (rule) => candidatesForRule(rule).length > 0,
  );
  const droppedRules = args.config.rules.filter(
    (rule) => candidatesForRule(rule).length === 0,
  );
  const configuredDefault =
    typeof args.config.default === "string"
      ? {
          model: args.config.default,
          thinkingLevel: args.config.default_thinking_level ?? null,
        }
      : null;
  const defaultCandidates = configuredDefault
    ? candidatesForTarget(
        configuredDefault.model,
        configuredDefault.thinkingLevel,
      )
    : [];
  const defaultTarget =
    configuredDefault && defaultCandidates.length > 0
      ? configuredDefault
      : null;

  const configuredCandidates = new Map<string, RoutingCandidate>();
  for (const rule of usableRules) {
    for (const candidate of candidatesForRule(rule)) {
      configuredCandidates.set(routingCandidateKey(candidate), candidate);
    }
  }
  for (const candidate of defaultCandidates) {
    configuredCandidates.set(routingCandidateKey(candidate), candidate);
  }
  const noRoutableRuleModels = configuredCandidates.size === 0;
  const orderedCandidates = orderCandidatesByCostDesc(
    [...configuredCandidates.values()],
    args.modelPrices,
  );

  const pruning = pruneSwitchCandidates({
    candidates: orderedCandidates,
    costEstimates: reorderEstimates(args.costEstimates, orderedCandidates),
    previousDecision: args.previousDecision,
    minSwitchSavingsRatio: MIN_SWITCH_SAVINGS_RATIO,
  });

  const survivors = new Set(pruning.candidates.map(routingCandidateKey));
  const orderIndex = new Map(
    pruning.candidates.map((candidate, index) => [
      routingCandidateKey(candidate),
      index,
    ]),
  );
  const survivingCandidatesForRule = (rule: CustomRouterRule) =>
    candidatesForRule(rule).filter((candidate) =>
      survivors.has(routingCandidateKey(candidate)),
    );
  const orderedRules = usableRules
    .filter((rule) => survivingCandidatesForRule(rule).length > 0)
    .sort((a, b) => {
      const firstIndex = Math.min(
        ...survivingCandidatesForRule(a).map(
          (candidate) => orderIndex.get(routingCandidateKey(candidate)) ?? 0,
        ),
      );
      const secondIndex = Math.min(
        ...survivingCandidatesForRule(b).map(
          (candidate) => orderIndex.get(routingCandidateKey(candidate)) ?? 0,
        ),
      );
      return firstIndex - secondIndex;
    });
  const survivingDefault =
    defaultTarget &&
    defaultCandidates.some((candidate) =>
      survivors.has(routingCandidateKey(candidate)),
    )
      ? defaultTarget
      : null;

  return {
    candidates: pruning.candidates,
    costEstimates: pruning.costEstimates,
    rules: orderedRules,
    defaultTarget: survivingDefault,
    audit: {
      dropped_rules: droppedRules,
      fallback_all_candidates: false,
      no_routable_rule_models: noRoutableRuleModels,
      pruning: pruning.audit,
    },
  };
}

// Most expensive models first. Thinking-level variants retain their incoming
// order because catalog rates are model-scoped while pair-specific projected
// cost is separately exposed to the selector.
export function orderCandidatesByCostDesc(
  candidates: RoutingCandidate[],
  modelPrices: Record<string, RouterModelPrice>,
): RoutingCandidate[] {
  return [...candidates].sort((a, b) => {
    const priceA = usablePrice(modelPrices[a.model]);
    const priceB = usablePrice(modelPrices[b.model]);
    if (priceA === null && priceB === null) return 0;
    if (priceA === null) return 1;
    if (priceB === null) return -1;
    if (priceA.output !== priceB.output) return priceB.output - priceA.output;
    return priceB.input - priceA.input;
  });
}

function usablePrice(price: RouterModelPrice | undefined): RouterModelPrice | null {
  return price && Number.isFinite(price.input) && Number.isFinite(price.output)
    ? price
    : null;
}

function reorderEstimates(
  estimates: CandidateCostEstimate[],
  orderedCandidates: RoutingCandidate[],
): CandidateCostEstimate[] {
  const byCandidate = new Map(
    estimates.map((estimate) => [
      routingCandidateKey({
        model: estimate.model,
        reasoningEffort: estimate.reasoning_effort,
      }),
      estimate,
    ]),
  );
  return orderedCandidates.flatMap((candidate) => {
    const estimate = byCandidate.get(routingCandidateKey(candidate));
    return estimate ? [estimate] : [];
  });
}
